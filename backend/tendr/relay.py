"""Relay transactional outbox records; duplicate wake-ups are harmless."""

import logging
from time import sleep

from redis.exceptions import RedisError
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError

from tendr.broker import JOBS, broker, invalidation_channel
from tendr.db import engine
from tendr.schema import outbox

logger = logging.getLogger(__name__)


def dispatch() -> bool:
    with engine("RELAY_DATABASE_URL").begin() as db:
        event = db.execute(
            select(outbox)
            .where(outbox.c.sent_at.is_(None))
            .order_by(outbox.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).one_or_none()
        if event is None:
            return False
        with broker().pipeline(transaction=True) as pipe:
            if event.job_id:
                pipe.lpush(JOBS, event.job_id)
            if event.office_id:
                pipe.publish(invalidation_channel("triager", event.office_id), "1")
            if event.provider_id:
                pipe.publish(invalidation_channel("provider", event.provider_id), "1")
            pipe.execute()
        db.execute(update(outbox).where(outbox.c.id == event.id).values(sent_at=func.now()))
        return True


def main() -> None:
    while True:
        try:
            if not dispatch():
                sleep(0.25)
        except (RedisError, SQLAlchemyError) as error:
            logger.warning("Outbox relay retrying: %s", type(error).__name__)
            sleep(2)


if __name__ == "__main__":
    main()
