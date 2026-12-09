import os
from functools import cache

from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.asyncio.retry import Retry as AsyncRetry
from redis.backoff import NoBackoff
from redis.retry import Retry

JOBS = "tendr:media:jobs"


def invalidation_channel(role: str, scope_id: str) -> str:
    return f"tendr:invalidate:{role}:{scope_id}"


@cache
def broker() -> Redis:
    return Redis.from_url(
        os.environ["REDIS_URL"],
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=4,
        retry=Retry(NoBackoff(), 0),
    )


@cache
def async_broker() -> AsyncRedis:
    return AsyncRedis.from_url(
        os.environ["REDIS_URL"],
        socket_connect_timeout=2,
        socket_timeout=3,
        retry=AsyncRetry(NoBackoff(), 0),
    )
