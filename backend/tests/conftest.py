import os
from secrets import token_hex

import pytest
from httpx import ASGITransport, AsyncClient

from tendr.cli import seed
from tendr.main import app


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session")
def postgres():
    if not all(os.getenv(name) for name in ("DATABASE_URL", "MIGRATION_DATABASE_URL")):
        pytest.skip("Provide API and migration URLs for an isolated migrated test database")
    if os.getenv("APP_ENV") not in {"local", "test"}:
        pytest.fail("Integration fixtures require APP_ENV=local or APP_ENV=test")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DEMO_MODE", "true")
        seed()
        yield


@pytest.fixture
def services(postgres):
    needed = (
        "WORKER_DATABASE_URL",
        "RELAY_DATABASE_URL",
        "REDIS_URL",
        "S3_ENDPOINT",
        "S3_PUBLIC_ENDPOINT",
        "S3_BUCKET",
        "S3_ACCESS_KEY",
        "S3_SECRET_KEY",
    )
    if not all(os.getenv(name) for name in needed):
        pytest.skip("Provide isolated worker, relay, Redis, and private storage settings")


@pytest.fixture
def api():
    def factory(address: str | None = None):
        transport = ASGITransport(app=app, client=(address or token_hex(12), 0))
        return AsyncClient(transport=transport, base_url="http://tendr.test")

    return factory


async def sign_in(
    client: AsyncClient, username: str, password: str | None = None
) -> dict[str, str]:
    password = password or f"{username.removesuffix('2')}-demo-2026!"
    response = await client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrfToken"]}
