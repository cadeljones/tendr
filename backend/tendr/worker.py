"""Validate media and publish playback derivatives. Docs: docs/domains/visit.md."""

import logging
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Literal

from botocore.exceptions import BotoCoreError, ClientError
from redis.exceptions import RedisError
from sqlalchemy import insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError

from tendr import storage
from tendr.broker import JOBS, broker
from tendr.db import engine, lock
from tendr.media_formats import FORMATS, MAX_BYTES, convert_media, verify_mp4
from tendr.schema import outbox, uploads
from tendr.security import audit_action

logger = logging.getLogger(__name__)
WORK_COLUMNS = tuple(
    uploads.c[name]
    for name in (
        "id",
        "office_id",
        "provider_id",
        "size",
        "storage_upload_id",
        "completed_parts",
        "status",
        "next_attempt_at",
        "attempts",
    )
)
LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 5
Result = Literal["ready", "failed", "abandoned", "retry"]


def claim(upload_id: str) -> RowMapping | None:
    with engine("WORKER_DATABASE_URL").begin() as db:
        lock(db, f"upload:{upload_id}")
        row = (
            db.execute(select(*WORK_COLUMNS).where(uploads.c.id == upload_id))
            .mappings()
            .one_or_none()
        )
        now = datetime.now(UTC)
        if (
            row is None
            or row.status not in {"uploading", "processing"}
            or row.next_attempt_at > now
        ):
            return None
        db.execute(
            update(uploads)
            .where(uploads.c.id == upload_id)
            .values(
                attempts=row.attempts + 1,
                next_attempt_at=now + LEASE,
            )
        )
        return row


def process(row: RowMapping) -> Result:
    location = storage.path(row.office_id, row.provider_id, row.id)
    if row.status == "uploading":
        storage.abort(location, row.storage_upload_id)
        return "abandoned"
    if not 0 < row.size <= MAX_BYTES:
        return "failed"
    info = storage.head(location)
    if info is None:
        storage.complete(location, row.storage_upload_id, row.completed_parts)
        info = storage.head(location)
        if info is None:
            return "retry"
    declared_suffix = storage.original_extension(info)
    legacy = declared_suffix is None and info.get("ContentType") == storage.LEGACY_TYPE
    suffix = ".mp4" if legacy else declared_suffix or ""
    file_format = FORMATS.get(suffix)
    if info["ContentLength"] != row.size or file_format is None:
        return "failed"
    with TemporaryDirectory() as directory:
        source = Path(directory) / f"original{suffix}"
        output = Path(directory) / f"playback{file_format.output_extension}"
        stored = storage.client().get_object(**location)
        with closing(stored["Body"]) as body, source.open("wb") as media:
            remaining = row.size
            started = monotonic()
            for chunk in body.iter_chunks(256 * 1024):
                if monotonic() - started > 60:
                    return "retry"
                remaining -= len(chunk)
                if remaining < 0:
                    return "failed"
                media.write(chunk)
        if remaining != 0:
            return "failed"
        if legacy:
            return "ready" if verify_mp4(str(source)) else "failed"
        if not convert_media(source, output, file_format):
            return "failed"
        with output.open("rb") as body:
            storage.client().put_object(
                **storage.derivative(location, file_format.output_extension),
                Body=body,
                ContentType=file_format.output_type,
                ContentLength=output.stat().st_size,
            )
        return "ready"


def finish(row: RowMapping, result: Result) -> None:
    attempt = row.attempts + 1
    if result == "retry" and row.status == "processing" and attempt >= MAX_ATTEMPTS:
        result = "failed"
    with engine("WORKER_DATABASE_URL").begin() as db:
        lock(db, f"upload:{row.id}")
        updated = db.execute(
            update(uploads)
            .where(
                uploads.c.id == row.id,
                uploads.c.status == row.status,
                uploads.c.attempts == attempt,
            )
            .values(
                status=row.status if result == "retry" else result,
                next_attempt_at=datetime.now(UTC)
                + timedelta(seconds=min(2 ** min(attempt, 8), 300)),
            )
        )
        if updated.rowcount != 1 or result == "retry":
            return
        audit_action(db, "media-worker", row.office_id, row.id, f"media-{result}")
        db.execute(
            insert(outbox).inline().values(office_id=row.office_id, provider_id=row.provider_id)
        )


def work(upload_id: str) -> None:
    row = claim(upload_id)
    if row is None:
        return
    try:
        result = process(row)
    except (BotoCoreError, ClientError, OSError) as error:
        logger.warning("Media operation retrying: %s", type(error).__name__)
        result = "retry"
    finish(row, result)


def reconcile() -> None:
    with engine("WORKER_DATABASE_URL").begin() as db:
        due = (
            db.execute(
                select(uploads.c.id)
                .where(
                    uploads.c.status.in_(("processing", "uploading")),
                    uploads.c.next_attempt_at <= datetime.now(UTC),
                )
                .order_by(uploads.c.next_attempt_at)
                .limit(10)
            )
            .scalars()
            .all()
        )
    for upload_id in due:
        work(upload_id)


def sweep_orphans() -> None:
    """Abort old multipart sessions left between storage creation and DB commit."""
    from os import environ

    bucket = environ["S3_BUCKET"]
    expiry = datetime.now(UTC) - timedelta(hours=2)
    pages = (
        storage.client()
        .get_paginator("list_multipart_uploads")
        .paginate(
            Bucket=bucket,
            Prefix=storage.PREFIX,
        )
    )
    for page in pages:
        for entry in page.get("Uploads", []):
            key = entry["Key"]
            if not key.startswith(storage.PREFIX) or entry["Initiated"] > expiry:
                continue
            upload_id = key.rsplit("/", 1)[-1].removesuffix(".mp4")
            with engine("WORKER_DATABASE_URL").begin() as db:
                lock(db, f"upload:{upload_id}")
                row = (
                    db.execute(select(*WORK_COLUMNS).where(uploads.c.id == upload_id))
                    .mappings()
                    .one_or_none()
                )
                if row and row.status in {"uploading", "processing"}:
                    continue
                storage.abort({"Bucket": bucket, "Key": key}, entry["UploadId"])


def main() -> None:
    next_reconcile, next_sweep = 0.0, 0.0
    while True:
        try:
            if monotonic() >= next_reconcile:
                reconcile()
                next_reconcile = monotonic() + 2
            if monotonic() >= next_sweep:
                next_sweep = monotonic() + 300
                sweep_orphans()
            job = broker().brpop([JOBS], timeout=1)
            if job:
                upload_id = job[1]
                work(upload_id.decode() if isinstance(upload_id, bytes) else upload_id)
        except (SQLAlchemyError, RedisError, BotoCoreError, ClientError) as error:
            logger.warning("Media worker recovering: %s", type(error).__name__)
            sleep(1)


if __name__ == "__main__":
    main()
