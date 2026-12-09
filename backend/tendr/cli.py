"""Restricted owner CLI. Docs: docs/decisions/0001-access.md."""

import argparse
import re
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import uuid4

from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as upsert

from tendr.db import demo_mode, engine
from tendr.schema import assignments, offices, patients, sessions, users
from tendr.security import PASSWORDS, audit_action


def seed() -> None:
    if not demo_mode():
        raise SystemExit("Seeding requires a local/test APP_ENV and explicit DEMO_MODE")
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        db.execute(
            upsert(offices).on_conflict_do_nothing(),
            [{"id": "demo-office"}, {"id": "other-office"}],
        )
        for username, role, office in (
            ("provider", "provider", "demo-office"),
            ("provider2", "provider", "demo-office"),
            ("triager", "triager", "demo-office"),
            ("triager2", "triager", "other-office"),
        ):
            row = db.execute(
                upsert(users)
                .values(
                    id=username,
                    username=username,
                    office_id=office,
                    role=role,
                    demo=True,
                    password_hash=PASSWORDS.hash(f"{role}-demo-2026!"),
                )
                .on_conflict_do_nothing()
            )
            if row.rowcount:
                audit_action(db, "cli", office, username, "demo-account-created")
        for patient_id, name, provider in (
            ("demo-patient", "Robin Example", "provider"),
            ("other-patient", "Sam Sample", "provider2"),
        ):
            db.execute(upsert(patients).values(id=patient_id, name=name).on_conflict_do_nothing())
            db.execute(
                upsert(assignments)
                .values(
                    provider_id=provider,
                    patient_id=patient_id,
                    office_id="demo-office",
                )
                .on_conflict_do_nothing()
            )


def issue_temporary(username: str, role: str | None, office: str | None) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,99}", username):
        raise SystemExit("Invalid username")
    secret = token_urlsafe(24)
    values = {
        "password_hash": PASSWORDS.hash(secret),
        "demo": False,
        "temporary_until": datetime.now(UTC) + timedelta(hours=24),
    }
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        user = (
            db.execute(select(users).where(users.c.username == username).with_for_update())
            .mappings()
            .one_or_none()
        )
        if user:
            if (role is not None and role != user.role) or (
                office is not None and office != user.office_id
            ):
                raise SystemExit("Role or office does not match the existing account")
            if not user.active:
                raise SystemExit("Account is revoked")
            db.execute(update(users).where(users.c.id == user.id).values(**values))
            db.execute(delete(sessions).where(sessions.c.user_id == user.id))
            audit_action(db, "cli", user.office_id, user.id, "temporary-password-reset")
        else:
            office_id = db.execute(
                select(offices.c.id).where(offices.c.id == office, offices.c.active.is_(True))
            ).scalar_one_or_none()
            if role not in {"provider", "triager"} or office_id is None:
                raise SystemExit("A new account requires --role and an active --office")
            user_id = str(uuid4())
            db.execute(
                insert(users).values(
                    id=user_id, username=username, role=role, office_id=office_id, **values
                )
            )
            audit_action(db, "cli", office_id, user_id, "temporary-account-created")
    return secret


def revoke(username: str) -> None:
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        user = db.execute(
            update(users)
            .where(users.c.username == username)
            .values(active=False)
            .returning(users.c.id, users.c.office_id)
        ).one_or_none()
        if not user:
            raise SystemExit("Account not found")
        db.execute(delete(sessions).where(sessions.c.user_id == user.id))
        audit_action(db, "cli", user.office_id, user.id, "account-revoked")


def manage_office(office: str, create: bool) -> None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}", office):
        raise SystemExit("Invalid office identifier")
    with engine("MIGRATION_DATABASE_URL").begin() as db:
        if create:
            db.execute(insert(offices).values(id=office))
        else:
            changed = db.execute(update(offices).where(offices.c.id == office).values(active=False))
            if not changed.rowcount:
                raise SystemExit("Office not found")
            db.execute(delete(sessions).where(sessions.c.office_id == office))
        audit_action(
            db, "cli", office, office, "office-created" if create else "office-deactivated"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed")
    temporary = commands.add_parser("issue-temporary")
    temporary.add_argument("username")
    temporary.add_argument("--role", choices=("provider", "triager"))
    temporary.add_argument("--office")
    commands.add_parser("revoke").add_argument("username")
    for command in ("create-office", "deactivate-office"):
        commands.add_parser(command).add_argument("office")
    args = parser.parse_args()
    match args.command:
        case "seed":
            seed()
        case "issue-temporary":
            print(issue_temporary(args.username.lower(), args.role, args.office))
        case "revoke":
            revoke(args.username.lower())
        case "create-office" | "deactivate-office":
            manage_office(args.office, args.command == "create-office")


if __name__ == "__main__":
    main()
