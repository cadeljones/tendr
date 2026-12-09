import json
import struct
import subprocess
from base64 import b64decode
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from botocore.exceptions import ClientError
from sqlalchemy import select, text, update

from tendr import storage, worker
from tendr.db import engine
from tendr.media_formats import HEIF, JPEG, MAX_BYTES, VIDEO, convert_media
from tendr.schema import uploads
from tests.conftest import sign_in
from tests.test_media import clip as clip
from tests.test_media import storage_request


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, timeout=30).stdout


@pytest.fixture
def iphone_like_mov(tmp_path):
    source = tmp_path / "landscape.mov"
    rotated = tmp_path / "rotated.mov"
    run(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=size=96x64:rate=12",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=800",
        "-t",
        "1",
        "-c:v",
        "libx265",
        "-x265-params",
        "pools=1:frame-threads=1",
        "-tag:v",
        "hvc1",
        "-c:a",
        "pcm_s16le",
        "-metadata",
        "comment=private-original",
        source,
    )
    run("ffmpeg", "-v", "error", "-display_rotation", "90", "-i", source, "-c", "copy", rotated)
    return rotated


@pytest.fixture
def exif_jpeg(tmp_path):
    source = tmp_path / "photo.jpeg"
    run("convert", "-size", "96x64", "gradient:", source)
    original = source.read_bytes()
    exif = b"Exif\0\0II" + struct.pack("<HIHHHIHHI", 42, 8, 1, 0x112, 3, 1, 6, 0, 0)
    source.write_bytes(
        original[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + original[2:]
    )
    return source


@pytest.fixture
def heic(tmp_path):
    """96x64 gradient encoded with libheif heif-enc -q 60 and x265."""
    source = tmp_path / "gradient.heic"
    source.write_bytes(
        b64decode("""
AAAAHGZ0eXBoZWl4AAAAAG1pZjFoZWl4bWlhZgAAAU9tZXRhAAAAAAAAACFoZGxyAAAAAAAA
AABwaWN0AAAAAAAAAAAAAAAAAAAAACJpbG9jAAAAAERAAAEAAQAAAAABcwABAAAAAAAAADEA
AAAjaWluZgAAAAAAAQAAABVpbmZlAgAAAAABAABodmMxAAAAAA5waXRtAAAAAAABAAAAz2lw
cnAAAACwaXBjbwAAAHNodmNDAQQIAAAAnfgAAAAAHvAA/Pz6+gAADwNgAAEAF0ABDAH//wQI
AAADAJ34AAADAAAeugJAYQABACdCAQEECAAAAwCd+AAAAwAAHsDCBBNlupJKa5sCAAADADIA
AAMAAhBiAAEAB0QBwXKwIkAAAAATY29scm5jbHgAAQANAAaAAAAAFGlzcGUAAAAAAAAAYAAA
AEAAAAAOcGl4aQAAAAABCgAAABdpcG1hAAAAAAAAAAEAAQSBAgMEAAAAOW1kYXQAAAAtKAGu
E8Celt3r1HQvRcNkUJu8Cm+vzjfjSS58VkwxZ2FPyL82hO9FUZifIOZ4
""")
    )
    return source


def test_decodes_real_heic_to_jpeg(heic, tmp_path):
    output = tmp_path / "preview.jpg"
    assert convert_media(heic, output, HEIF)
    assert run("identify", "-format", "%m %wx%h", output) == b"JPEG 96x64"


def test_converts_real_hevc_mov_to_oriented_mp4(iphone_like_mov, tmp_path):
    output = tmp_path / "playback.mp4"
    assert convert_media(iphone_like_mov, output, VIDEO)
    probe = json.loads(
        run("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", output)
    )
    video, audio = probe["streams"]
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["width"], video["height"]) == (64, 96)
    assert not video.get("side_data_list")
    assert audio["codec_name"] == "aac"
    assert "comment" not in probe["format"]["tags"]
    assert b"private-original" not in output.read_bytes()
    assert worker.verify_mp4(str(output))
    assert not worker.verify_mp4(str(iphone_like_mov))


def test_jpeg_derivative_applies_orientation_and_strips_exif(exif_jpeg, tmp_path):
    output = tmp_path / "preview.jpg"
    assert convert_media(exif_jpeg, output, JPEG)
    assert run("identify", "-format", "%wx%h", output) == b"64x96"
    assert b"Exif\0\0" not in output.read_bytes()


@pytest.mark.parametrize(("encoder", "rate"), [("mpeg4", "12"), ("libx264", "1/121")])
def test_rejects_unsupported_video_codec_or_duration(encoder, rate, tmp_path):
    source = tmp_path / "input.mov"
    run(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=size=64x64:rate={rate}",
        "-frames:v",
        "1",
        "-c:v",
        encoder,
        source,
    )
    output = tmp_path / "playback.mp4"
    assert not convert_media(source, output, VIDEO)
    assert not output.exists()


async def create_upload(provider, headers, filename, mime, size):
    return await provider.post(
        "/api/uploads",
        headers=headers,
        json={
            "patientId": "demo-patient",
            "filename": filename,
            "contentType": mime,
            "size": size,
        },
    )


async def submit_report(provider, headers, attachment_ids):
    response = await provider.post(
        "/api/reports",
        headers=headers,
        json={
            "idempotencyKey": str(uuid4()),
            "patientId": "demo-patient",
            "observations": "Synthetic M2 media",
            "vitals": {"pulse": 70, "bloodPressure": "110/75"},
            "attachmentIds": attachment_ids,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def upload_one_part(provider, headers, blob, upload_id, data):
    url = f"/api/uploads/{upload_id}"
    signed = await provider.post(url + "/parts", headers=headers, json={"partNumber": 1})
    assert signed.status_code == 200, signed.text
    target, host = storage_request(signed.json()["url"])
    assert (await blob.put(target, headers=host, content=data)).is_success
    progress = await provider.get(url)
    assert [part["partNumber"] for part in progress.json()["completedParts"]] == [1]
    completion = await provider.post(url + "/complete", headers=headers, json={})
    assert completion.status_code == 200, completion.text
    assert completion.json()["status"] == "pending"


@pytest.mark.anyio
async def test_reaper_rechecks_attachment_and_retries_object_deletion(
    api, services, exif_jpeg, monkeypatch
):
    database = engine("MIGRATION_DATABASE_URL")
    data = exif_jpeg.read_bytes()
    async with api() as provider, httpx.AsyncClient() as blob:
        headers = await sign_in(provider, "provider")
        ids = []
        originals = []
        for name in ("expired", "attached", "recent"):
            response = await create_upload(provider, headers, f"{name}.jpg", "", len(data))
            assert response.status_code == 200, response.text
            upload_id = response.json()["id"]
            ids.append(upload_id)
            await upload_one_part(provider, headers, blob, upload_id, data)
            worker.work(upload_id)
            with database.connect() as db:
                row = db.execute(select(uploads).where(uploads.c.id == upload_id)).one()
                assert row.status == "ready"
                originals.append(storage.path(row.office_id, row.provider_id, row.id))
        with database.begin() as db:
            db.execute(
                update(uploads)
                .where(uploads.c.id.in_(ids[:2]))
                .values(next_attempt_at=datetime.now(UTC) - timedelta(days=8))
            )
        work_db = engine("WORKER_DATABASE_URL")
        with work_db.connect() as db:
            candidates = set(
                db.execute(text("SELECT id FROM public.expired_unattached_media()")).scalars()
            )
        assert candidates.intersection(ids) == set(ids[:2])
        report = await submit_report(provider, headers, [ids[1]])
        amended = await provider.post(
            f"/api/reports/{report['id']}/amend",
            headers=headers,
            json={
                "baseVersion": 1,
                "idempotencyKey": str(uuid4()),
                "observations": "Corrected without attachments",
                "vitals": {"pulse": 70, "bloodPressure": "110/75"},
                "attachmentIds": [],
            },
        )
        assert amended.is_success, amended.text
        with work_db.begin() as db:
            db.execute(text("SELECT public.retire_unattached_media(:id)"), {"id": ids[1]})

        client = storage.client()
        delete = client.delete_object

        def fail_derivative(**location):
            if location == storage.derivative(originals[0], ".jpg"):
                raise ClientError({"Error": {"Code": "ServiceUnavailable"}}, "DeleteObject")
            return delete(**location)

        with monkeypatch.context() as patch:
            patch.setattr(client, "delete_object", fail_derivative)
            worker.sweep_completed()
        assert (await provider.get(f"/api/uploads/{ids[0]}")).status_code == 404
        assert storage.head(originals[0]) is None
        assert storage.head(storage.derivative(originals[0], ".jpg")) is not None
        with work_db.begin() as db:
            reset = text(
                "UPDATE media_maintenance.pending_deletes SET retry_at = now() WHERE id = :id"
            )
            assert db.execute(reset, {"id": ids[0]}).rowcount == 1
        worker.sweep_completed()
        assert storage.head(storage.derivative(originals[0], ".jpg")) is None
        for upload_id, original in zip(ids[1:], originals[1:], strict=True):
            assert (await provider.get(f"/api/uploads/{upload_id}")).status_code == 200
            assert storage.head(original) is not None
            assert storage.head(storage.derivative(original, ".jpg")) is not None


@pytest.mark.anyio
async def test_private_derivatives_and_independent_failures(
    api, services, iphone_like_mov, exif_jpeg
):
    async with api() as provider, api() as triager, httpx.AsyncClient() as blob:
        headers = await sign_in(provider, "provider")
        await sign_in(triager, "triager")
        jpeg, mov = exif_jpeg.read_bytes(), iphone_like_mov.read_bytes()
        for filename, mime in [("fake.png", ""), ("fake.jpg", "video/mp4"), ("../bad.mov", "")]:
            assert (await create_upload(provider, headers, filename, mime, 1)).status_code == 422
        assert (
            await create_upload(provider, headers, "huge.mov", "", MAX_BYTES + 1)
        ).status_code == 422
        files = [
            ("Phone.MOV", "Video/QuickTime; codecs=hvc1", mov),
            ("Photo.JPEG", "", jpeg),
            ("wrong.heic", "application/octet-stream", jpeg),
        ]
        ids = []
        for filename, mime, data in files:
            created = await create_upload(provider, headers, filename, mime, len(data))
            assert created.status_code == 200, created.text
            ids.append(created.json()["id"])
        report = await submit_report(provider, headers, ids)
        assert [item["kind"] for item in report["attachments"]] == ["video", "image", "image"]
        for upload_id, (_, _, data) in zip(ids, files, strict=True):
            await upload_one_part(provider, headers, blob, upload_id, data)
        interrupted = worker.claim(ids[0])
        assert interrupted is not None
        assert worker.process(interrupted) == "ready"
        original = storage.path(interrupted.office_id, interrupted.provider_id, ids[0])
        derivative = storage.derivative(original, ".mp4")
        assert storage.head(derivative)["ContentType"] == "video/mp4"
        assert (await triager.get(f"/api/attachments/{ids[0]}/playback")).status_code == 409
        with engine("MIGRATION_DATABASE_URL").begin() as db:
            db.execute(
                update(uploads)
                .where(uploads.c.id == ids[0])
                .values(next_attempt_at=datetime.now(UTC))
            )
        for upload_id in reversed(ids):
            worker.work(upload_id)

        case = (await triager.get(f"/api/triage/{report['id']}")).json()
        assert [item["status"] for item in case["attachments"]] == ["ready", "ready", "failed"]
        for upload_id, output_type, signature in zip(
            ids[:2],
            ["video/mp4", "image/jpeg"],
            [b"ftyp", b"\xff\xd8\xff"],
            strict=True,
        ):
            playback = await triager.get(f"/api/attachments/{upload_id}/playback")
            assert playback.status_code == 200, playback.text
            target, host = storage_request(playback.json()["url"])
            partial = await blob.get(target, headers=host | {"Range": "bytes=0-31"})
            assert partial.status_code == 206
            assert partial.headers["content-type"] == output_type
            assert partial.headers["content-range"].startswith("bytes 0-31/")
            assert signature in partial.content
            assert f"/{upload_id}/playback." in target.path
            unsig_original = target.copy_with(
                path=target.path.split(f"/{upload_id}/")[0] + f"/{upload_id}.mp4", query=None
            )
            assert (await blob.get(unsig_original, headers=host)).status_code == 403
        assert (await triager.get(f"/api/attachments/{ids[2]}/playback")).status_code == 409


@pytest.mark.anyio
async def test_only_m1_ready_mp4_falls_back_to_original(api, services, clip, iphone_like_mov):
    async with api() as provider, api() as triager, httpx.AsyncClient() as blob:
        headers = await sign_in(provider, "provider")
        await sign_in(triager, "triager")
        old = await create_upload(provider, headers, "old.mp4", "video/mp4", len(clip))
        legacy_id = old.json()["id"]
        with engine("MIGRATION_DATABASE_URL").begin() as db:
            row = db.execute(select(uploads).where(uploads.c.id == legacy_id)).one()
            location = storage.path(row.office_id, row.provider_id, legacy_id)
            storage.abort(location, row.storage_upload_id)
            storage.client().put_object(**location, Body=clip, ContentType=storage.LEGACY_TYPE)
            db.execute(update(uploads).where(uploads.c.id == legacy_id).values(status="ready"))

        mov = iphone_like_mov.read_bytes()
        new = await create_upload(
            provider, headers, "new.mp4", "application/octet-stream", len(mov)
        )
        new_id = new.json()["id"]
        await submit_report(provider, headers, [legacy_id, new_id])
        await upload_one_part(provider, headers, blob, new_id, mov)
        worker.work(new_id)
        new_url = f"/api/attachments/{new_id}/playback"
        assert (await triager.get(new_url)).status_code == 200
        original = storage.path(row.office_id, row.provider_id, new_id)
        assert storage.original_extension(storage.head(original)) == ".mp4"
        storage.client().delete_object(**storage.derivative(original, ".mp4"))
        assert (await triager.get(new_url)).status_code == 409

        legacy = await triager.get(f"/api/attachments/{legacy_id}/playback")
        target, host = storage_request(legacy.json()["url"])
        result = await blob.get(target, headers=host)
        assert result.headers["content-type"] == "video/mp4"
        assert result.content == clip
