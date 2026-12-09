"""Data-free invalidation and reconnect catch-up. Docs: docs/decisions/0002-workflow-and-delivery.md."""

import asyncio
from collections.abc import AsyncGenerator
from time import monotonic

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from tendr.broker import async_broker, invalidation_channel
from tendr.db import engine
from tendr.security import Actor, authenticate

REVALIDATE_SECONDS = 5


def current_actor(token: str | None) -> Actor:
    with engine().begin() as db:
        actor = authenticate(db, token)
        if actor.setup:
            raise HTTPException(403, "Password setup required")
        return actor


async def valid(token: str | None, actor: Actor) -> bool:
    try:
        current = await run_in_threadpool(current_actor, token)
    except HTTPException, SQLAlchemyError:
        return False
    return current == actor


def event(name: str) -> str:
    return f"event: {name}\ndata: {{}}\n\n"


async def stream(token: str | None, actor: Actor) -> AsyncGenerator[str]:
    channel = invalidation_channel(
        actor.role, actor.office_id if actor.role == "triager" else actor.id
    )
    paused = False
    while await valid(token, actor):
        try:
            async with async_broker().pubsub() as subscriber:
                await subscriber.subscribe(channel)
                next_check = monotonic() + REVALIDATE_SECONDS
                last_message = monotonic()
                while True:
                    message = await subscriber.get_message(timeout=1)
                    if message:
                        last_message = monotonic()
                        if message["type"] in {"subscribe", "message"}:
                            if not await valid(token, actor):
                                yield event("revoked")
                                return
                            paused = False
                            next_check = monotonic() + REVALIDATE_SECONDS
                            yield event("invalidate")
                    if monotonic() - last_message > 2 * REVALIDATE_SECONDS:
                        raise RedisError("Subscriber heartbeat timed out")
                    if monotonic() >= next_check:
                        if not await valid(token, actor):
                            yield event("revoked")
                            return
                        await subscriber.ping("tendr")
                        next_check = monotonic() + REVALIDATE_SECONDS
                        yield ": keep-alive\n\n"
        except RedisError, OSError:
            if not paused:
                paused = True
                yield event("paused")
            await asyncio.sleep(1)
    yield event("revoked")
