import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import insert, select, update

from tendr.db import engine
from tendr.schema import audit, case_history, report_versions, uploads, users
from tendr.security import PASSWORDS, Actor, scope
from tests.conftest import sign_in


def submission(attachments=()):
    return {
        "idempotencyKey": str(uuid4()),
        "patientId": "demo-patient",
        "observations": "Initial synthetic observations",
        "vitals": {"pulse": 80, "bloodPressure": "120/80"},
        "attachmentIds": list(attachments),
    }


def amendment(base_version, attachments=()):
    return {
        "baseVersion": base_version,
        "idempotencyKey": str(uuid4()),
        "observations": "Corrected synthetic observations",
        "vitals": {"pulse": 82, "bloodPressure": "120/80"},
        "attachmentIds": list(attachments),
    }


def seed_attachment(filename, *, size=10, status="uploading"):
    media_id = str(uuid4())
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        db.execute(
            insert(uploads).values(
                id=media_id,
                provider_id="provider",
                office_id="demo-office",
                patient_id="demo-patient",
                filename=filename,
                size=size,
                status=status,
                expires_at=datetime.now(UTC),
                next_attempt_at=datetime.now(UTC),
            )
        )
    return media_id


def seed_colleague(*, active=True):
    username = f"colleague-{uuid4().hex}"
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        db.execute(
            insert(users).values(
                id=username,
                username=username,
                office_id="demo-office",
                role="triager",
                active=active,
                password_hash=PASSWORDS.hash("synthetic-colleague-2026!"),
            )
        )
    return username


@pytest.mark.anyio
async def test_amendment_history_and_versioned_closure(api, postgres):
    colleague_id = seed_colleague()
    async with (
        api() as provider,
        api() as triager,
        api() as colleague,
        api() as peer,
        api() as outside,
    ):
        provider_headers = await sign_in(provider, "provider")
        triage_headers = await sign_in(triager, "triager")
        colleague_headers = await sign_in(colleague, colleague_id, "synthetic-colleague-2026!")
        await sign_in(peer, "provider2")
        await sign_in(outside, "triager2")
        original = await provider.post("/api/reports", headers=provider_headers, json=submission())
        assert original.status_code == 200, original.text
        initial = original.json()
        provider_url = f"/api/reports/{initial['id']}"
        case_url = f"/api/triage/{initial['id']}"
        assert (await peer.get(provider_url)).status_code == 404
        assert (await peer.get(provider_url + "/versions")).status_code == 404
        assert (await outside.get(case_url + "/versions")).status_code == 404
        assert (await provider.get(provider_url + "/versions")).json() == [initial]

        claim = {"assigneeId": "triager", "expectedAssigneeId": None}
        assert (
            await triager.post(case_url + "/claim", headers=triage_headers, json=claim)
        ).status_code == 200
        first_review = {"version": 1, "readyAttachmentIds": []}
        first_close = {"outcome": "Original closure"}
        for action, payload in (
            ("flag", {"reason": "Original flag"}),
            ("outreach", {"outcome": "Original outreach"}),
            ("review", first_review),
            ("follow-up", first_close),
        ):
            response = await colleague.post(
                f"{case_url}/{action}", headers=colleague_headers, json=payload
            )
            assert response.status_code == 200, response.text
        payload = amendment(1)
        amended = await provider.post(
            provider_url + "/amend", headers=provider_headers, json=payload
        )
        assert amended.status_code == 200, amended.text
        corrected = amended.json()
        assert corrected["version"] == 2
        assert corrected["history"] == [] and corrected["assigneeId"] is None
        detail = (await triager.get(case_url)).json()
        assert detail["followUpOutcome"] is None
        assert detail["flagReason"] == "Original flag"
        assert detail["lastOutreach"] == "Original outreach"
        assert (detail["assigneeId"], detail["assigneeUsername"]) == ("triager", "triager")
        assert [entry["actor"] for entry in detail["history"]] == ["triager"] + [colleague_id] * 4
        assert detail["history"][-1]["outcome"] == "Original closure"
        assert (await provider.get(provider_url)).json() == corrected
        assert (await triager.get(case_url + "/versions")).json() == [initial, corrected]

        stale_review = await triager.post(
            case_url + "/review", headers=triage_headers, json=first_review
        )
        assert stale_review.status_code == 409
        new_review = await colleague.post(
            case_url + "/review", headers=colleague_headers, json=first_review | {"version": 2}
        )
        assert new_review.status_code == 200
        for stale in (first_close, first_close | {"version": 1}):
            assert (
                await triager.post(case_url + "/follow-up", headers=triage_headers, json=stale)
            ).status_code == 409
        closed = await triager.post(
            case_url + "/follow-up",
            headers=triage_headers,
            json={"version": 2, "outcome": "New closure"},
        )
        assert closed.json()["followUpOutcome"] == "New closure"
        assert closed.json()["history"][-1]["actor"] == "triager"

        concurrent = await asyncio.gather(
            *(
                provider.post(provider_url + "/amend", headers=provider_headers, json=amendment(2))
                for _ in range(2)
            )
        )
        assert sorted(response.status_code for response in concurrent) == [200, 409]
        assert (
            next(response.json()["version"] for response in concurrent if response.is_success) == 3
        )
        assert (
            await provider.post(provider_url + "/amend", headers=provider_headers, json=payload)
        ).json() == corrected
        changed = payload | {"observations": "Different retry"}
        for rejected in (changed, amendment(1)):
            assert (
                await provider.post(
                    provider_url + "/amend", headers=provider_headers, json=rejected
                )
            ).status_code == 409
    with engine().begin() as db:
        scope(db, Actor("provider", "provider", "provider", "demo-office"))
        assert not db.execute(select(case_history)).all()
        assert (
            len(
                db.execute(
                    select(report_versions).where(report_versions.c.report_id == initial["id"])
                ).all()
            )
            == 3
        )
        scope(db, Actor("triager2", "triager2", "triager", "other-office"))
        assert not db.execute(
            select(report_versions).where(report_versions.c.report_id == initial["id"])
        ).all()
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        entries = db.execute(
            select(audit.c.actor, audit.c.outcome)
            .where(audit.c.target == initial["id"], audit.c.action == "follow-up-recorded")
            .order_by(audit.c.id)
        ).all()
        assert entries == [(colleague_id, "ok"), ("triager", "ok")]
        assert (
            db.execute(
                select(audit.c.id).where(
                    audit.c.target == initial["id"], audit.c.action == "report-amended"
                )
            ).rowcount
            == 2
        )


@pytest.mark.anyio
async def test_claim_compare_and_swap(api, postgres):
    colleague_id = seed_colleague()
    inactive_id = seed_colleague(active=False)
    async with api() as provider, api() as triager, api() as colleague:
        provider_headers = await sign_in(provider, "provider")
        triage_headers = await sign_in(triager, "triager")
        colleague_headers = await sign_in(colleague, colleague_id, "synthetic-colleague-2026!")
        report = await provider.post("/api/reports", headers=provider_headers, json=submission())
        claim_url = f"/api/triage/{report.json()['id']}/claim"
        for assignee in ("triager2", "provider2", inactive_id):
            response = await triager.post(
                claim_url,
                headers=triage_headers,
                json={"assigneeId": assignee, "expectedAssigneeId": None},
            )
            assert response.status_code == 404
        attempts = await asyncio.gather(
            triager.post(
                claim_url,
                headers=triage_headers,
                json={"assigneeId": colleague_id, "expectedAssigneeId": None},
            ),
            colleague.post(
                claim_url,
                headers=colleague_headers,
                json={"assigneeId": "triager", "expectedAssigneeId": None},
            ),
        )
        assert sorted(response.status_code for response in attempts) == [200, 409]
        winner = next(
            response.json()["assigneeId"] for response in attempts if response.status_code == 200
        )
        result = await colleague.post(
            claim_url,
            headers=colleague_headers,
            json={"assigneeId": None, "expectedAssigneeId": winner},
        )
        assert result.json()["assigneeId"] is None
        assert result.json()["history"][-1]["actor"] == colleague_id


@pytest.mark.anyio
async def test_media_membership_frozen_and_scoped_to_current_review(api, postgres):
    clip = seed_attachment("clip.MOV")
    image = seed_attachment("picture.HEIC", status="failed")
    new_image = seed_attachment("another.jpg", status="ready")
    oversize = [seed_attachment(f"big-{index}.mp4", size=64 * 1024 * 1024) for index in range(3)]
    async with api() as provider, api() as triager:
        provider_headers = await sign_in(provider, "provider")
        triage_headers = await sign_in(triager, "triager")
        original = await provider.post(
            "/api/reports", headers=provider_headers, json=submission([clip, image])
        )
        assert original.status_code == 200, original.text
        report = original.json()
        assert [media["kind"] for media in report["attachments"]] == ["video", "image"]
        provider_url = f"/api/reports/{report['id']}"
        case_url = f"/api/triage/{report['id']}"
        assert (
            await provider.post("/api/reports", headers=provider_headers, json=submission([clip]))
        ).status_code == 404
        assert (
            await provider.post(
                provider_url + "/amend", headers=provider_headers, json=amendment(1, oversize)
            )
        ).status_code == 422
        with engine("MIGRATION_DATABASE_URL").begin() as db:
            db.execute(update(uploads).where(uploads.c.id == clip).values(status="ready"))
        assert (await provider.get(provider_url)).json()["attachments"][0]["status"] == "ready"
        assert (await provider.get(provider_url + "/versions")).json() == [report]

        for action, payload in (
            ("review", {"version": 1, "readyAttachmentIds": [clip]}),
            ("dispose-media", {"attachmentId": image, "reason": "Unavailable"}),
        ):
            assert (
                await triager.post(f"{case_url}/{action}", headers=triage_headers, json=payload)
            ).status_code == 200
        changed = await provider.post(
            provider_url + "/amend", headers=provider_headers, json=amendment(1, [new_image, image])
        )
        assert [media["id"] for media in changed.json()["attachments"]] == [new_image, image]
        assert (
            await triager.post(
                case_url + "/review",
                headers=triage_headers,
                json={"version": 2, "readyAttachmentIds": [clip]},
            )
        ).status_code == 409
        assert (
            await triager.post(
                case_url + "/review",
                headers=triage_headers,
                json={"version": 2, "readyAttachmentIds": [new_image]},
            )
        ).status_code == 200
        assert (
            await triager.post(
                case_url + "/follow-up",
                headers=triage_headers,
                json={"version": 2, "outcome": "Still blocked"},
            )
        ).status_code == 409
        versions = (await triager.get(case_url + "/versions")).json()
        assert versions == [report, changed.json()]
