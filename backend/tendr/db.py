import os
from functools import cache

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import InvalidRequestError


@cache
def engine(variable: str = "DATABASE_URL"):
    url = os.environ[variable]
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    connection_pool = create_engine(url, pool_pre_ping=True, hide_parameters=True)
    if variable == "DATABASE_URL":
        event.listen(connection_pool, "connect", verify_api_role)
    return connection_pool


def verify_api_role(connection, _record) -> None:
    # Fail closed if the migrator or another RLS-bypassing role is wired into the API.
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT NOT (rolsuper OR rolbypassrls OR EXISTS (
                SELECT 1 FROM pg_class AS rel
                JOIN pg_namespace AS ns ON ns.oid = rel.relnamespace
                WHERE ns.nspname = 'public' AND rel.relrowsecurity
                  AND pg_has_role(rel.relowner, 'USAGE')
            ))
            FROM pg_roles WHERE rolname = current_user
        """)
        accepted = cursor.fetchone()[0]
    connection.rollback()
    if not accepted:
        raise InvalidRequestError("API database role can bypass row-level security")


def lock(db: Connection, key: str) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


def demo_mode() -> bool:
    return local_mode() and (os.getenv("DEMO_MODE", "").lower() in {"1", "true", "yes"})


def local_mode() -> bool:
    return os.getenv("APP_ENV", "production") in {"development", "dev", "local", "test"}
