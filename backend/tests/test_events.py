import asyncio
import os
from contextlib import aclosing
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from sqlalchemy import insert

from tendr import events, relay
from tendr.broker import broker, invalidation_channel
from tendr.cli import issue_temporary, revoke
from tendr.db import engine
from tendr.schema import outbox
from tendr.security import COOKIE
from tests.conftest import sign_in


@pytest.mark.anyio
async def test_sse_recovers_after_subscriber_disconnect_and_revalidates_revocation(
    api, services, monkeypatch
):
    label = f"tendr-test-{uuid4().hex}"
    recovered = Redis.from_url(
        os.environ["REDIS_URL"], client_name=label, retry=Retry(NoBackoff(), 0)
    )
    async with recovered, api() as client:
        username = f"stream-{uuid4().hex}"
        secret = issue_temporary(username, "triager", "demo-office")
        headers = await sign_in(client, username, secret)
        assert (
            await client.post(
                "/api/auth/password",
                headers=headers,
                json={
                    "password": "test-permanent-password!",
                },
            )
        ).status_code == 200
        token = client.cookies[COOKIE]
        actor = events.current_actor(token)
        monkeypatch.setattr(events, "async_broker", lambda: recovered)
        async with aclosing(events.stream(token, actor)) as stream:
            assert (
                await asyncio.wait_for(anext(stream), timeout=5)
                == "event: invalidate\ndata: {}\n\n"
            )
            channel = invalidation_channel("triager", actor.office_id)
            assert broker().publish(channel, "secret must not reach browser") >= 1
            assert (
                await asyncio.wait_for(anext(stream), timeout=5)
                == "event: invalidate\ndata: {}\n\n"
            )
            clients = [
                entry for entry in broker().client_list(_type="pubsub") if entry["name"] == label
            ]
            assert len(clients) == 1
            assert broker().client_kill_filter(_id=clients[0]["id"]) == 1
            assert await asyncio.wait_for(anext(stream), timeout=6) == "event: paused\ndata: {}\n\n"
            with engine("MIGRATION_DATABASE_URL").begin() as db:
                db.execute(insert(outbox).values(office_id=actor.office_id))
            while relay.dispatch():
                pass
            assert (
                await asyncio.wait_for(anext(stream), timeout=6)
                == "event: invalidate\ndata: {}\n\n"
            )
            revoke(username)
            assert (
                await asyncio.wait_for(anext(stream), timeout=8) == "event: revoked\ndata: {}\n\n"
            )
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
