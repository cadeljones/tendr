import os
import subprocess
from asyncio import gather
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from botocore.exceptions import ClientError
from redis.exceptions import RedisError
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from tendr import codec, media, relay, storage, worker
from tendr.broker import broker, invalidation_channel
from tendr.db import engine
from tendr.schema import audit, uploads
from tests.conftest import sign_in


def storage_request(url: str) -> tuple[httpx.URL, dict[str, str]]:
    signed = httpx.URL(url)
    internal = httpx.URL(os.environ["S3_ENDPOINT"])
    return (
        signed.copy_with(scheme=internal.scheme, host=internal.host, port=internal.port),
        {"Host": signed.netloc.decode()},
    )


@pytest.fixture
def clip(tmp_path):
    filename = tmp_path / "synthetic.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=size=96x96:rate=12",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            filename,
        ],
        check=True,
    )
    return filename.read_bytes()


def test_mp4_probe_accepts_decodable_video_and_rejects_fake_header(clip, tmp_path):
    filename = tmp_path / "verify.mp4"
    filename.write_bytes(clip)
    assert worker.verify_mp4(str(filename))
    filename.write_bytes(clip[:256])
    assert not worker.verify_mp4(str(filename))


def test_worker_reconciles_despite_independent_dependency_failures(monkeypatch):
    calls = []
    clock = [0]

    def reconcile(*, sandbox):
        assert sandbox
        calls.append("db")
        if clock[0] == 0:
            raise SQLAlchemyError

    def sweep_completed():
        calls.append("completed")
        raise ClientError({"Error": {"Code": "ServiceUnavailable"}}, "DeleteObject")

    def sweep_orphans():
        calls.append("orphans")

    def poll():
        calls.append("redis")
        if clock[0] == 0:
            raise RedisError
        raise KeyboardInterrupt

    def sleep(_seconds):
        clock[0] += 3

    monkeypatch.setattr(worker, "monotonic", lambda: clock[0])
    monkeypatch.setattr(worker, "sleep", sleep)
    monkeypatch.setattr(worker, "reconcile", reconcile)
    monkeypatch.setattr(worker, "sweep_completed", sweep_completed)
    monkeypatch.setattr(worker, "sweep_orphans", sweep_orphans)
    monkeypatch.setattr(worker, "poll_jobs", poll)
    with pytest.raises(KeyboardInterrupt):
        worker.main()
    assert calls == ["db", "completed", "orphans", "redis", "db", "redis"]


async def begin_visit(api, clip):
    headers = await sign_in(api, "provider")
    created = await api.post(
        "/api/uploads",
        headers=headers,
        json={
            "patientId": "demo-patient",
            "filename": "sample.mp4",
            "contentType": "video/mp4",
            "size": len(clip),
        },
    )
    assert created.status_code == 200, created.text
    upload = created.json()
    submitted = await api.post(
        "/api/reports",
        headers=headers,
        json={
            "idempotencyKey": str(uuid4()),
            "patientId": "demo-patient",
            "observations": "Synthetic",
            "vitals": {"pulse": 70, "bloodPressure": "110/75"},
            "attachmentIds": [upload["id"]],
        },
    )
    assert submitted.status_code == 200, submitted.text
    return headers, upload, submitted.json()


@pytest.mark.anyio
async def test_storage_confirmed_resume_late_review_and_retry_safe_worker(api, services, clip):
    padding = storage.PART_SIZE
    clip += padding.to_bytes(4, "big") + b"free" + bytes(padding - 8)
    async with (
        api() as provider,
        api() as peer,
        api() as triager,
        api() as outside,
        httpx.AsyncClient() as blob,
    ):
        headers, upload, report = await begin_visit(provider, clip)
        triage_headers = await sign_in(triager, "triager")
        peer_headers = await sign_in(peer, "provider2")
        await sign_in(outside, "triager2")
        upload_id = upload["id"]
        upload_url = f"/api/uploads/{upload_id}"
        case_url = f"/api/triage/{report['id']}"
        playback_url = f"/api/attachments/{upload_id}/playback"
        assert (await triager.get(case_url)).json()["attachments"][0]["status"] == "pending"
        assert (await peer.get(upload_url)).status_code == 404
        assert (
            await peer.post(upload_url + "/parts", headers=peer_headers, json={"partNumber": 1})
        ).status_code == 404
        assert (await triager.get(playback_url)).status_code == 409
        assert (await outside.get(playback_url)).status_code == 404
        outreach = await triager.post(
            case_url + "/outreach", headers=triage_headers, json={"outcome": "Left a message"}
        )
        assert outreach.status_code == 200, outreach.text
        assert outreach.json()["lastOutreach"] == "Left a message"
        assert outreach.json()["followUpOutcome"] is None
        assert (
            await triager.post(
                case_url + "/review",
                headers=triage_headers,
                json={"version": 1, "readyAttachmentIds": []},
            )
        ).status_code == 200
        for number in (1, 2):
            signed = await provider.post(
                upload_url + "/parts", headers=headers, json={"partNumber": number}
            )
            assert signed.status_code == 200, signed.text
            part_size = upload["partSize"]
            target, host = storage_request(signed.json()["url"])
            part = clip[(number - 1) * part_size : number * part_size]
            assert "content-length" in target.params["X-Amz-SignedHeaders"].split(";")
            if number == 2:
                for wrong_size in (part[:-1], part + b"\0"):
                    assert not (await blob.put(target, headers=host, content=wrong_size)).is_success
                assert len((await provider.get(upload_url)).json()["completedParts"]) == 1
            response = await blob.put(target, headers=host, content=part)
            assert response.is_success, response.text
            progress = (await provider.get(upload_url)).json()
            assert [item["partNumber"] for item in progress["completedParts"]] == list(
                range(1, number + 1)
            )
            assert progress["completedParts"][-1]["etag"] == response.headers["etag"]
            if number == 1:
                assert (
                    await provider.post(upload_url + "/complete", headers=headers, json={})
                ).status_code == 409
        complete = await provider.post(upload_url + "/complete", headers=headers, json={})
        assert complete.json()["status"] == "pending"
        interrupted = worker.claim(upload_id)
        assert interrupted is not None
        storage.complete(
            storage.path(interrupted.office_id, interrupted.provider_id, upload_id),
            interrupted.storage_upload_id,
            interrupted.completed_parts,
        )
        with engine("MIGRATION_DATABASE_URL").begin() as db:
            db.execute(
                update(uploads)
                .where(uploads.c.id == upload_id)
                .values(
                    next_attempt_at=datetime.now(UTC) - timedelta(seconds=1),
                )
            )
        worker.reconcile()
        worker.work(upload_id)
        assert (await provider.post(upload_url + "/complete", headers=headers, json={})).json()[
            "status"
        ] == "ready"
        with engine("MIGRATION_DATABASE_URL").connect() as db:
            assert (
                db.execute(
                    select(func.count())
                    .select_from(audit)
                    .where(
                        audit.c.target == upload_id,
                        audit.c.action == "media-ready",
                    )
                ).scalar_one()
                == 1
            )
        outcome = {"outcome": "Reached patient"}
        assert (
            await triager.post(case_url + "/follow-up", headers=triage_headers, json=outcome)
        ).status_code == 409
        assert (
            await triager.post(
                case_url + "/review",
                headers=triage_headers,
                json={"version": 1, "readyAttachmentIds": []},
            )
        ).status_code == 409
        ready = await triager.post(
            case_url + "/review",
            headers=triage_headers,
            json={"version": 1, "readyAttachmentIds": [upload_id]},
        )
        assert ready.json()["reviewedAttachmentIds"] == [upload_id]
        assert (await provider.get(upload_url)).json()["completedParts"] == progress[
            "completedParts"
        ]
        playable = (await triager.get(playback_url)).json()["url"]
        target, host = storage_request(playable)
        partial = await blob.get(target, headers=host | {"Range": "bytes=0-31"})
        assert partial.status_code == 206
        assert partial.content == clip[:32]
        assert (await blob.get(target.copy_with(query=None), headers=host)).status_code == 403
        assert (await peer.get(playback_url)).status_code == 404
        assert (await outside.get(playback_url)).status_code == 404
        assert (
            await triager.post(case_url + "/follow-up", headers=triage_headers, json=outcome)
        ).json()["followUpOutcome"] == outcome["outcome"]


@pytest.mark.anyio
async def test_abandonment_requires_audited_disposition(api, services, clip):
    async with api() as provider, api() as triager:
        headers, upload, report = await begin_visit(provider, clip)
        triage_headers = await sign_in(triager, "triager")
        upload_id = upload["id"]
        case_url = f"/api/triage/{report['id']}"
        with engine("MIGRATION_DATABASE_URL").begin() as db:
            expired = datetime.now(UTC) - timedelta(minutes=1)
            db.execute(
                update(uploads)
                .where(uploads.c.id == upload_id)
                .values(
                    expires_at=expired,
                    next_attempt_at=expired,
                )
            )
        worker.work(upload_id)
        assert (
            await provider.post(f"/api/uploads/{upload_id}/complete", headers=headers, json={})
        ).status_code == 409
        reviewed = await triager.post(
            case_url + "/review",
            headers=triage_headers,
            json={"version": 1, "readyAttachmentIds": []},
        )
        assert reviewed.json()["attachments"][0]["status"] == "abandoned"
        outcome = {"outcome": "Phone follow-up completed"}
        assert (
            await triager.post(case_url + "/follow-up", headers=triage_headers, json=outcome)
        ).status_code == 409
        assert (
            await triager.post(
                case_url + "/dispose-media",
                headers=triage_headers,
                json={"attachmentId": upload_id, "reason": "Never uploaded"},
            )
        ).status_code == 200
        assert (
            await triager.post(case_url + "/follow-up", headers=triage_headers, json=outcome)
        ).status_code == 200


@pytest.mark.anyio
async def test_upload_quota_serializes_concurrent_creates(api, services, monkeypatch):
    database = engine("MIGRATION_DATABASE_URL")
    usernames = ("provider", "provider2")
    with database.connect() as db:
        counts = db.execute(
            select(uploads.c.provider_id, func.count().label("active"))
            .where(
                uploads.c.provider_id.in_(usernames),
                or_(
                    uploads.c.status == "processing",
                    (uploads.c.status == "uploading") & (uploads.c.expires_at > func.now()),
                ),
            )
            .group_by(uploads.c.provider_id)
        )
        active = {row.provider_id: row.active for row in counts}
    primary, peer_name = sorted(
        usernames, key=lambda username: active.get(username, 0), reverse=True
    )
    monkeypatch.setattr(media, "MAX_IN_FLIGHT", active.get(primary, 0) + 1)
    async with api() as provider, api() as other:
        headers = await sign_in(provider, primary)
        other_headers = await sign_in(other, peer_name)
        body = {
            "patientId": "demo-patient",
            "filename": "sample.mp4",
            "contentType": "",
            "size": 10,
        }
        first, second = await gather(
            provider.post("/api/uploads", headers=headers, json=body),
            provider.post("/api/uploads", headers=headers, json=body),
        )
        assert sorted([first.status_code, second.status_code]) == [200, 429]
        peer = await other.post("/api/uploads", headers=other_headers, json=body)
        assert peer.status_code == 200, peer.text
        ids = [response.json()["id"] for response in (first, second, peer) if response.is_success]
        expired = datetime.now(UTC) - timedelta(seconds=1)
        with database.begin() as db:
            db.execute(
                update(uploads)
                .where(uploads.c.id.in_(ids))
                .values(expires_at=expired, next_attempt_at=expired)
            )
        for upload_id in ids:
            worker.work(upload_id)


@pytest.mark.anyio
async def test_sandbox_outage_retries_and_expired_final_lease_invalidates(
    api, services, clip, tmp_path, monkeypatch
):
    monkeypatch.setattr(codec, "SOCKET", tmp_path / "missing.sock")

    def reject_local_codec(*args):
        pytest.fail("deployed worker fell back to a local codec")

    monkeypatch.setattr(worker, "convert_media", reject_local_codec)
    monkeypatch.setattr(worker, "verify_mp4", reject_local_codec)
    async with api() as provider, api() as triager, httpx.AsyncClient() as blob:
        headers, upload, report = await begin_visit(provider, clip)
        await sign_in(triager, "triager")
        upload_id = upload["id"]
        upload_url = f"/api/uploads/{upload_id}"
        signed = await provider.post(upload_url + "/parts", headers=headers, json={"partNumber": 1})
        target, host = storage_request(signed.json()["url"])
        assert (await blob.put(target, headers=host, content=clip)).is_success
        assert (await provider.post(upload_url + "/complete", headers=headers, json={})).is_success
        worker.work(upload_id, sandbox=True)
        database = engine("MIGRATION_DATABASE_URL")
        with database.begin() as db:
            row = db.execute(select(uploads).where(uploads.c.id == upload_id)).one()
            assert (row.status, row.attempts) == ("processing", 1)
            db.execute(
                update(uploads)
                .where(uploads.c.id == upload_id)
                .values(
                    attempts=worker.MAX_ATTEMPTS,
                    next_attempt_at=datetime.now(UTC) - timedelta(seconds=1),
                )
            )
        while relay.dispatch():
            pass
        with broker().pubsub() as events:
            channel = invalidation_channel("triager", row.office_id)
            events.subscribe(channel)
            assert events.get_message(timeout=2)["type"] == "subscribe"
            worker.reconcile(sandbox=True)
            assert relay.dispatch()
            message = events.get_message(timeout=2)
            assert (message["channel"], message["data"]) == (channel, "1")
        worker.work(upload_id, sandbox=True)
        case = await triager.get(f"/api/triage/{report['id']}")
        assert case.json()["attachments"][0]["status"] == "failed"
        with database.connect() as db:
            attempts = db.execute(select(uploads.c.attempts).where(uploads.c.id == upload_id))
            assert attempts.scalar_one() == worker.MAX_ATTEMPTS
