import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert, select, text, update
from sqlalchemy.exc import InvalidRequestError, ProgrammingError

from tendr import security
from tendr.cli import issue_temporary, revoke
from tendr.db import engine
from tendr.schema import login_limits
from tendr.security import Actor, rate_key, scope, take_login_attempt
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
        directory = {row["id"] for row in (await provider.get("/api/patients")).json()}
        assert expected_patients <= directory
        assert {row["id"] for row in (await peer.get("/api/patients")).json()} == directory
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
        assert (await peer.get(f"/api/reports/{report['id']}")).status_code == 404
        assert report["id"] not in {row["id"] for row in (await peer.get("/api/reports")).json()}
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
        assert set(db.execute(text("SELECT id FROM patients")).scalars()) >= {
            "demo-patient",
            "other-patient",
        }
    with pooled.begin() as db:
        assert db.execute(text("SELECT pg_backend_pid()")).scalar_one() == db_id
        assert db.execute(text("SELECT id FROM patients")).scalars().all() == []
        scope(db, Actor("outside", "outside", "provider", "other-office"))
        assert not {"demo-patient", "other-patient"}.intersection(
            db.execute(text("SELECT id FROM patients")).scalars()
        )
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
                rate_key=rate_key("ip", address), window_start=datetime.now(UTC), attempts=30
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


@pytest.mark.anyio
async def test_login_commits_both_limits_before_hashing_and_throttles_user_across_ips(
    api, postgres, monkeypatch
):
    username = f"rate-{uuid4().hex}"
    first, second = "192.0.2.5", "192.0.2.6"
    key = rate_key("username", username)
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        db.execute(
            insert(login_limits).values(rate_key=key, window_start=datetime.now(UTC), attempts=14)
        )

    def check_committed(_credential, _password):
        with engine("MIGRATION_DATABASE_URL").connect() as db:
            counts = db.execute(
                select(login_limits.c.rate_key, login_limits.c.attempts).where(
                    login_limits.c.rate_key.in_([key, rate_key("ip", first)])
                )
            )
            assert {stored_key: count for stored_key, count in counts} == {
                key: 15,
                rate_key("ip", first): 1,
            }
        return False

    monkeypatch.setattr(security, "verify_password", check_committed)
    async with api(first) as client, api(second) as other:
        assert (
            await client.post(
                "/api/auth/login", json={"username": username.upper(), "password": "incorrect"}
            )
        ).status_code == 401
        assert (
            await other.post(
                "/api/auth/login", json={"username": username, "password": "incorrect"}
            )
        ).status_code == 429
    with engine("MIGRATION_DATABASE_URL").connect() as db:
        assert (
            db.scalar(
                select(login_limits.c.attempts).where(
                    login_limits.c.rate_key == rate_key("ip", second)
                )
            )
            == 1
        )


def test_login_limit_recycles_expired_keys_without_growing_shard(postgres, monkeypatch):
    monkeypatch.setattr(security, "LOGIN_SHARD_CAPACITY", 2)
    prefix = f"test-limit-{uuid4().hex}:ab:"
    first, second, third = [prefix + suffix for suffix in ("a", "b", "c")]
    with engine().begin() as db:
        assert take_login_attempt(db, first, 30)
        assert take_login_attempt(db, second, 30)
        assert not take_login_attempt(db, third, 30)
        db.execute(
            update(login_limits)
            .where(login_limits.c.rate_key == first)
            .values(window_start=datetime.now(UTC) - timedelta(minutes=6))
        )
        assert take_login_attempt(db, third, 30)
        assert set(
            db.scalars(
                select(login_limits.c.rate_key).where(
                    login_limits.c.rate_key.in_([first, second, third])
                )
            )
        ) == {second, third}


@pytest.mark.anyio
async def test_concurrent_logins_can_only_consume_temporary_password_once(api, postgres):
    username = f"parallel-{uuid4().hex}"
    password = issue_temporary(username, "provider", "demo-office")
    async with api() as first, api() as second:
        results = await asyncio.gather(
            *(
                client.post("/api/auth/login", json={"username": username, "password": password})
                for client in (first, second)
            )
        )
    assert sorted(result.status_code for result in results) == [200, 401]
    assert next(result for result in results if result.status_code == 200).json()["setupRequired"]


@pytest.mark.anyio
async def test_normal_password_change_requires_current_password_and_revokes_sessions(api, postgres):
    username = f"change-{uuid4().hex}"
    temporary = issue_temporary(username, "provider", "demo-office")
    previous, replacement = "first-permanent-password!", "second-permanent-password!"
    async with api() as client, api() as second:
        setup = await sign_in(client, username, temporary)
        assert (
            await client.post("/api/auth/password", headers=setup, json={"password": previous})
        ).status_code == 200
        headers = await sign_in(second, username, previous)
        payload = {"password": replacement}
        assert (
            await second.post("/api/auth/password", headers=headers, json=payload)
        ).status_code == 400
        assert (
            await second.post(
                "/api/auth/password", headers=headers, json=payload | {"currentPassword": temporary}
            )
        ).status_code == 403
        changed = await second.post(
            "/api/auth/password", headers=headers, json=payload | {"currentPassword": previous}
        )
        assert changed.status_code == 200
        assert changed.json()["csrfToken"] != headers["X-CSRF-Token"]
        assert (await client.get("/api/auth/session")).status_code == 401
        assert (
            await client.post("/api/auth/login", json={"username": username, "password": previous})
        ).status_code == 401
        await sign_in(client, username, replacement)
