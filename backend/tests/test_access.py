import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert, text
from sqlalchemy.exc import InvalidRequestError, ProgrammingError

from tendr.cli import issue_temporary, revoke
from tendr.db import engine
from tendr.schema import login_limits
from tendr.security import Actor, digest, scope
from tests.conftest import sign_in


@pytest.mark.anyio
async def test_temporary_setup_csrf_rotation_and_revocation(api, postgres):
    username = f"temporary-{uuid4().hex}"
    secret = issue_temporary(username, "triager", "demo-office")
    assert len(secret) == 8
    async with api() as client, api() as replay:
        headers = await sign_in(client, username, secret)
        assert (await client.get("/api/auth/session")).json()["setupRequired"] is True
        assert (await client.get("/api/triage")).status_code == 403
        assert (await client.get("/api/events")).status_code == 403
        assert (
            await replay.post(
                "/api/auth/login",
                json={
                    "username": username,
                    "password": secret,
                },
            )
        ).status_code == 401
        payload = {"password": "new-test-password-2026!"}
        assert (await client.post("/api/auth/password", json=payload)).status_code == 403
        replay.cookies.update(client.cookies)
        changed = await client.post("/api/auth/password", headers=headers, json=payload)
        assert changed.json()["setupRequired"] is False
        assert changed.json()["csrfToken"] != headers["X-CSRF-Token"]
        assert (await replay.get("/api/auth/session")).status_code == 401
        assert (await client.get("/api/triage")).status_code == 200
        await sign_in(replay, username, payload["password"])
        revoke(username)
        assert (await client.get("/api/auth/session")).status_code == 401
        assert (await replay.get("/api/auth/session")).status_code == 401


@pytest.mark.anyio
async def test_demo_disabled_in_production_and_password_not_echoed(api, postgres, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    async with api() as client:
        denied = await client.post(
            "/api/auth/login",
            json={
                "username": "provider",
                "password": "provider-demo-2026!",
            },
        )
        assert denied.status_code == 401
        invalid = await client.post("/api/auth/login", json={"username": "", "password": "secret!"})
        assert invalid.status_code == 422
        assert "secret!" not in invalid.text


@pytest.mark.anyio
async def test_report_scope_and_idempotency(api, postgres):
    async with api() as provider, api() as peer, api() as triager, api() as outside:
        headers = await sign_in(provider, "provider")
        await sign_in(peer, "provider2")
        triage_headers = await sign_in(triager, "triager")
        await sign_in(outside, "triager2")
        expected_patients = {"demo-patient", "other-patient"}
        assert {
            row["id"] for row in (await provider.get("/api/patients")).json()
        } == expected_patients
        assert {row["id"] for row in (await peer.get("/api/patients")).json()} == expected_patients
        payload = {
            "idempotencyKey": str(uuid4()),
            "patientId": "demo-patient",
            "observations": "Synthetic",
            "vitals": {"pulse": 80, "bloodPressure": "120/80"},
            "attachmentIds": [],
        }
        assert (await provider.post("/api/reports", json=payload)).status_code == 403
        report = (await provider.post("/api/reports", headers=headers, json=payload)).json()
        retry = (await provider.post("/api/reports", headers=headers, json=payload)).json()
        assert report == retry
        assert (
            await provider.post(
                "/api/reports", headers=headers, json=payload | {"observations": "Changed"}
            )
        ).status_code == 409
        assert (await peer.get("/api/reports")).json() == []
        assert (await provider.get("/api/triage")).status_code == 403
        location = f"/api/triage/{report['id']}"
        assert (await outside.get(location)).status_code == 404
        assert (await triager.get(location)).json() == report
        flag = await triager.post(
            location + "/flag", headers=triage_headers, json={"reason": "Test"}
        )
        assert flag.json()["flagReason"] == "Test"
        provider_copy = (await provider.get("/api/reports")).json()
        assert [item for item in provider_copy if item["id"] == report["id"]][0][
            "flagReason"
        ] is None
        with engine("MIGRATION_DATABASE_URL").connect() as db:
            assert (
                db.execute(
                    text(
                        "SELECT count(*) FROM audit WHERE target=:report AND action='report-submitted'"
                    ),
                    {"report": report["id"]},
                ).scalar_one()
                == 1
            )


def test_rls_resets_on_same_connection_and_service_roles_cannot_read_reports(postgres):
    pooled = create_engine(engine().url, pool_size=1, max_overflow=0)
    with pooled.begin() as db:
        db_id = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
        scope(db, Actor("provider", "provider", "provider", "demo-office"))
        assert set(db.execute(text("SELECT id FROM patients")).scalars()) == {
            "demo-patient",
            "other-patient",
        }
    with pooled.begin() as db:
        assert db.execute(text("SELECT pg_backend_pid()")).scalar_one() == db_id
        assert db.execute(text("SELECT id FROM patients")).scalars().all() == []
        scope(db, Actor("outside", "outside", "provider", "other-office"))
        assert db.execute(text("SELECT id FROM patients")).scalars().all() == []
    pooled.dispose()
    with engine().begin() as db, pytest.raises(ProgrammingError):
        db.execute(text("SELECT actor FROM audit"))


def test_service_roles_cannot_read_clinical_reports(services):
    for name in ("WORKER_DATABASE_URL", "RELAY_DATABASE_URL"):
        with engine(name).begin() as db, pytest.raises(ProgrammingError):
            db.execute(text("SELECT observations FROM reports"))


def test_api_refuses_database_owner(postgres, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["MIGRATION_DATABASE_URL"])
    misconfigured = engine.__wrapped__()
    try:
        with pytest.raises(InvalidRequestError, match="can bypass row-level security"):
            misconfigured.connect()
    finally:
        misconfigured.dispose()


@pytest.mark.anyio
async def test_login_throttles_busy_sources_even_with_valid_credentials(api, postgres):
    address = f"rate-{uuid4().hex}"
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        db.execute(
            insert(login_limits).values(
                rate_key=digest(f"login:{address}"), window_start=datetime.now(UTC), attempts=30
            )
        )
    async with api(address) as client:
        response = await client.post(
            "/api/auth/login",
            json={
                "username": "provider",
                "password": "provider-demo-2026!",
            },
        )
        assert response.status_code == 429
        assert "retry-after" in response.headers
        assert not client.cookies
