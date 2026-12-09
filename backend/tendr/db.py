import os
from functools import cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection


@cache
def engine(variable: str = "DATABASE_URL"):
    url = os.environ[variable]
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


def lock(db: Connection, key: str) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


def demo_mode() -> bool:
    return local_mode() and (os.getenv("DEMO_MODE", "").lower() in {"1", "true", "yes"})


def local_mode() -> bool:
    return os.getenv("APP_ENV", "production") in {"development", "dev", "local", "test"}
