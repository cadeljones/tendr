import re
from asyncio import gather
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tendr.cli import issue_temporary, manage_office
from tendr.db import engine
from tendr.events import current_actor, valid
from tendr.security import COOKIE, PASSWORDS, Actor, scope
from tests.conftest import sign_in

OFFICE = "/api/office"


@pytest.mark.anyio
async def test_office_handoff_uses_existing_single_use_login_and_revocation(api, postgres, caplog):
    caplog.set_level("INFO")
    username = f"office-provider-{uuid4().hex}"
    permanent = "office-test-permanent-password!"
    async with api() as staff, api() as provider, api() as replay, api() as outside:
        headers = await sign_in(staff, "triager")
        outside_headers = await sign_in(outside, "triager2")
        payload = {"username": username.upper(), "role": "provider"}
        assert (await staff.post(f"{OFFICE}/staff", json=payload)).status_code == 403
        created = await staff.post(f"{OFFICE}/staff", headers=headers, json=payload)
        assert created.status_code == 200, created.text
        assert created.headers["cache-control"] == "no-store"
        account = created.json()
        account_id = account["id"]
        secret = account.pop("temporaryPassword")
        assert re.fullmatch(r"[2-9A-HJ-NP-Z]{8}", secret)
        assert account == {
            "id": account_id,
            "username": username,
            "role": "provider",
            "active": True,
        }
        assert account in (await staff.get(f"{OFFICE}/staff")).json()
        assert account_id not in {
            row["id"] for row in (await outside.get(f"{OFFICE}/staff")).json()
        }
        assert (
            await outside.post(f"{OFFICE}/staff", headers=outside_headers, json=payload)
        ).status_code == 409
        for operation in ("reset", "revoke"):
            denied = await outside.post(
                f"{OFFICE}/staff/{account_id}/{operation}", headers=outside_headers
            )
            assert denied.status_code == 404

        with engine("MIGRATION_DATABASE_URL").connect() as db:
            credential = db.execute(
                text("""
                SELECT password_hash, temporary_until > now() AS valid,
                    temporary_until < now() + interval '25 hours' AS bounded
                FROM users WHERE id = :target
            """),
                {"target": account_id},
            ).one()
        assert credential.valid and credential.bounded
        assert credential.password_hash.startswith("$argon2id$")
        assert PASSWORDS.verify(credential.password_hash, secret)

        setup_headers = await sign_in(provider, username, secret)
        assert (await provider.get("/api/auth/session")).json()["setupRequired"]
        assert (await provider.get("/api/patients")).status_code == 403
        assert (
            await replay.post("/api/auth/login", json={"username": username, "password": secret})
        ).status_code == 401
        changed = await provider.post(
            "/api/auth/password", headers=setup_headers, json={"password": permanent}
        )
        assert changed.status_code == 200, changed.text
        assert not changed.json()["setupRequired"]
        assert (await provider.get(f"{OFFICE}/staff")).status_code == 403
        old_token = provider.cookies[COOKIE]
        old_actor = current_actor(old_token)

        reset = await staff.post(f"{OFFICE}/staff/{account_id}/reset", headers=headers)
        assert reset.status_code == 200, reset.text
        replacement = reset.json()["temporaryPassword"]
        assert re.fullmatch(r"[2-9A-HJ-NP-Z]{8}", replacement)
        assert replacement != secret
        assert (await provider.get("/api/auth/session")).status_code == 401
        assert not await valid(old_token, old_actor)
        assert (
            await replay.post("/api/auth/login", json={"username": username, "password": permanent})
        ).status_code == 401

        with engine("MIGRATION_DATABASE_URL").begin() as db:
            db.execute(
                text(
                    "UPDATE users SET temporary_until = now() - interval '1 minute' WHERE id = :target"
                ),
                {"target": account_id},
            )
        assert (
            await replay.post(
                "/api/auth/login", json={"username": username, "password": replacement}
            )
        ).status_code == 401

        reset = await staff.post(f"{OFFICE}/staff/{account_id}/reset", headers=headers)
        assert reset.status_code == 200, reset.text
        latest = reset.json()["temporaryPassword"]
        setup_headers = await sign_in(provider, username, latest)
        changed = await provider.post(
            "/api/auth/password", headers=setup_headers, json={"password": permanent}
        )
        assert changed.status_code == 200, changed.text
        live_token = provider.cookies[COOKIE]
        live_actor = current_actor(live_token)
        revoked = await staff.post(f"{OFFICE}/staff/{account_id}/revoke", headers=headers)
        assert revoked.status_code == 204, revoked.text
        assert (await provider.get("/api/auth/session")).status_code == 401
        assert not await valid(live_token, live_actor)
        assert (account | {"active": False}) in (await staff.get(f"{OFFICE}/staff")).json()
        assert (
            await staff.post(f"{OFFICE}/staff/{account_id}/reset", headers=headers)
        ).status_code == 404

    with engine("MIGRATION_DATABASE_URL").connect() as db:
        actions = db.execute(
            text("""
            SELECT actor, office_id, action FROM audit WHERE target = :target AND actor = 'triager'
                AND outcome = 'ok' ORDER BY id
        """),
            {"target": account_id},
        ).all()
    assert actions == [
        ("triager", "demo-office", "temporary-account-created"),
        ("triager", "demo-office", "temporary-password-reset"),
        ("triager", "demo-office", "temporary-password-reset"),
        ("triager", "demo-office", "account-revoked"),
    ]
    assert not any(password in caplog.text for password in (secret, replacement, latest, permanent))


@pytest.mark.anyio
async def test_office_keeps_last_staff_with_access(api, postgres):
    office = f"lockout-{uuid4().hex}"
    original = f"staff-{uuid4().hex}"
    username = f"office-triager-{uuid4().hex}"
    manage_office(office, True)
    initial = issue_temporary(original, "triager", office)
    password = {"password": "staff-test-permanent-password!"}
    async with api() as staff, api() as incoming:
        setup = await sign_in(staff, original, initial)
        changed = await staff.post("/api/auth/password", headers=setup, json=password)
        assert changed.status_code == 200, changed.text
        headers = {"X-CSRF-Token": changed.json()["csrfToken"]}
        original_id = changed.json()["user"]["id"]
        last = f"{OFFICE}/staff/{original_id}"
        created = await staff.post(
            f"{OFFICE}/staff", headers=headers, json={"username": username, "role": "triager"}
        )
        assert created.status_code == 200, created.text
        account = created.json()
        setup = await sign_in(incoming, username, account["temporaryPassword"])
        assert (await incoming.get(f"{OFFICE}/staff")).status_code == 403
        assert (await staff.post(last + "/revoke", headers=headers)).status_code == 409
        assert (await staff.post(last + "/reset", headers=headers)).status_code == 409
        changed = await incoming.post("/api/auth/password", headers=setup, json=password)
        assert changed.status_code == 200, changed.text
        new_headers = {"X-CSRF-Token": changed.json()["csrfToken"]}
        incoming_route = f"{OFFICE}/staff/{account['id']}/revoke"
        responses = await gather(
            staff.post(incoming_route, headers=headers),
            incoming.post(last + "/revoke", headers=new_headers),
        )
        assert set(response.status_code for response in responses) <= {204, 401, 409}
        original_session, incoming_session = await gather(
            staff.get("/api/auth/session"), incoming.get("/api/auth/session")
        )
        assert 200 in {original_session.status_code, incoming_session.status_code}
        if original_session.status_code == incoming_session.status_code == 200:
            assert (await incoming.post(last + "/revoke", headers=new_headers)).status_code == 204
            original_session = await staff.get("/api/auth/session")
            assert original_session.status_code == 401
        survivor, route, csrf = (
            (staff, last + "/revoke", headers)
            if original_session.status_code == 200
            else (incoming, incoming_route, new_headers)
        )
        assert (await survivor.post(route, headers=csrf)).status_code == 409


@pytest.mark.anyio
async def test_patient_directory_scope_and_reassignment_preserve_submitted_case(api, postgres):
    outside_provider = f"outside-{uuid4().hex}"
    issue_temporary(outside_provider, "provider", "other-office")
    async with api() as staff, api() as outside, api() as provider, api() as replacement:
        headers = await sign_in(staff, "triager")
        outside_headers = await sign_in(outside, "triager2")
        submit_headers = await sign_in(provider, "provider")
        await sign_in(replacement, "provider2")

        seeded = await staff.get(f"{OFFICE}/patients")
        assert {patient["id"]: patient["providerIds"] for patient in seeded.json()}.items() >= {
            "demo-patient": ["provider"],
            "other-patient": ["provider2"],
        }.items()
        assert (await provider.get(f"{OFFICE}/patients")).status_code == 403
        created = await staff.post(
            f"{OFFICE}/patients", headers=headers, json={"name": " Synthetic Office Patient "}
        )
        assert created.status_code == 200, created.text
        patient = created.json()
        target = patient["id"]
        assert patient == {"id": target, "name": "Synthetic Office Patient", "providerIds": []}
        assignment = f"{OFFICE}/patients/{target}/assignments"
        assert patient in (await staff.get(f"{OFFICE}/patients")).json()
        assert target not in {
            item["id"] for item in (await outside.get(f"{OFFICE}/patients")).json()
        }
        assert (
            await outside.post(assignment, headers=outside_headers, json={"providerIds": []})
        ).status_code == 404

        assigned = await staff.post(
            assignment, headers=headers, json={"providerIds": ["provider", "provider"]}
        )
        assert assigned.status_code == 200, assigned.text
        assert assigned.json() == patient | {"providerIds": ["provider"]}
        outside_id = next(
            row["id"]
            for row in (await outside.get(f"{OFFICE}/staff")).json()
            if row["username"] == outside_provider
        )
        for invalid in (outside_id, "triager", "unknown-provider"):
            assert (
                await staff.post(
                    assignment, headers=headers, json={"providerIds": ["provider2", invalid]}
                )
            ).status_code == 404
        assert assigned.json() in (await staff.get(f"{OFFICE}/patients")).json()

        report = await provider.post(
            "/api/reports",
            headers=submit_headers,
            json={
                "idempotencyKey": str(uuid4()),
                "patientId": target,
                "observations": "Synthetic",
                "vitals": {"pulse": 80, "bloodPressure": "120/80"},
                "attachmentIds": [],
            },
        )
        assert report.status_code == 200, report.text
        location = f"/api/triage/{report.json()['id']}"
        assert (
            await staff.post(assignment, headers=headers, json={"providerIds": ["provider2"]})
        ).json() == patient | {"providerIds": ["provider2"]}
        assert target not in {item["id"] for item in (await provider.get("/api/patients")).json()}
        assert target in {item["id"] for item in (await replacement.get("/api/patients")).json()}
        assert (await staff.get(location)).status_code == 200
        assert (await outside.get(location)).status_code == 404
        assert (
            await staff.post(assignment, headers=headers, json={"providerIds": []})
        ).json() == patient


def test_office_routines_check_context_and_keep_table_and_service_grants_narrow(postgres):
    for statement, state in (
        ("SELECT * FROM public.office_staff()", "PT403"),
        ("SELECT public.office_scope(false)", "42501"),
        ("SELECT * FROM public.office_patients", "42501"),
        ("UPDATE public.users SET active = false", "42501"),
        ("UPDATE public.assignments SET active = false", "42501"),
    ):
        with engine().begin() as db, pytest.raises(DBAPIError) as failure:
            db.execute(text(statement))
        assert getattr(failure.value.orig, "sqlstate", None) == state

    for actor in (
        Actor("provider", "provider", "provider", "demo-office"),
        Actor("triager", "triager", "triager", "other-office"),
        Actor("triager", "triager", "triager", "demo-office", setup=True),
    ):
        with engine().begin() as db, pytest.raises(DBAPIError) as failure:
            scope(db, actor)
            db.execute(text("SELECT * FROM public.office_patients(NULL)"))
        assert getattr(failure.value.orig, "sqlstate", None) == "PT403"

    with engine().connect() as db:
        assert (
            db.execute(
                text("""
            SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public' AND starts_with(p.proname, 'office_')
              AND (has_function_privilege('tendr_worker', p.oid, 'EXECUTE')
                   OR has_function_privilege('tendr_relay', p.oid, 'EXECUTE'))
        """)
            ).scalar_one()
            == 0
        )
