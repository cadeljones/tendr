"""Validate media and publish playback derivatives. Docs: docs/domains/visit.md."""

import logging
from collections.abc import Generator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Literal

from botocore.exceptions import BotoCoreError, ClientError
from redis.exceptions import RedisError
from sqlalchemy import insert, select, text, update
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import SQLAlchemyError

from tendr import codec, storage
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
DEPENDENCY_ERRORS = (SQLAlchemyError, RedisError, BotoCoreError, ClientError)


def exhausted(row: RowMapping) -> Result:
    return "failed" if row.status == "processing" else "abandoned"


def record_terminal(db: Connection, row: RowMapping, result: Result) -> None:
    audit_action(db, "media-worker", row.office_id, row.id, f"media-{result}")
    db.execute(insert(outbox).inline().values(office_id=row.office_id, provider_id=row.provider_id))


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
        if row.attempts >= MAX_ATTEMPTS:
            result = exhausted(row)
            db.execute(
                update(uploads)
                .where(uploads.c.id == upload_id)
                .values(status=result, next_attempt_at=now)
            )
            record_terminal(db, row, result)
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


@contextmanager
def current_attempt(row: RowMapping) -> Generator[bool]:
    with engine("WORKER_DATABASE_URL").begin() as db:
        lock(db, f"upload:{row.id}")
        active = db.execute(
            select(uploads.c.id).where(
                uploads.c.id == row.id,
                uploads.c.status == row.status,
                uploads.c.attempts == row.attempts + 1,
            )
        ).scalar_one_or_none()
        yield active is not None


def process(row: RowMapping, *, sandbox: bool = False) -> Result:
    location = storage.path(row.office_id, row.provider_id, row.id)
    if row.status == "uploading":
        if not row.storage_upload_id:
            return "abandoned"
        with current_attempt(row) as current:
            if not current:
                return "retry"
            storage.abort(location, row.storage_upload_id)
        return "abandoned"
    if not 0 < row.size <= MAX_BYTES:
        return "failed"
    info = storage.head(location)
    if info is None:
        manifest = row.completed_parts
        if not row.storage_upload_id or not isinstance(manifest, list) or not manifest:
            return "failed"
        with current_attempt(row) as current:
            if not current:
                return "retry"
            storage.complete(location, row.storage_upload_id, manifest)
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
        if sandbox:
            valid = codec.request(source, output, legacy=legacy)
        elif legacy:
            valid = verify_mp4(str(source))
        else:
            valid = convert_media(source, output, file_format)
        if not valid:
            return "failed"
        if legacy:
            return "ready"
        with current_attempt(row) as current, output.open("rb") as body:
            if not current:
                return "retry"
            storage.client().put_object(
                **storage.derivative(location, file_format.output_extension),
                Body=body,
                ContentType=file_format.output_type,
                ContentLength=output.stat().st_size,
            )
        return "ready"


def finish(row: RowMapping, result: Result) -> None:
    attempt = row.attempts + 1
    if result == "retry" and attempt >= MAX_ATTEMPTS:
        result = exhausted(row)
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
                + timedelta(seconds=2**attempt if result == "retry" else 0),
            )
        )
        if updated.rowcount != 1 or result == "retry":
            return
        record_terminal(db, row, result)


def work(upload_id: str, *, sandbox: bool = False) -> None:
    row = claim(upload_id)
    if row is None:
        return
    try:
        result = process(row, sandbox=sandbox)
    except (BotoCoreError, ClientError, OSError) as error:
        logger.warning("Media operation retrying: %s", type(error).__name__)
        result = "retry"
    finish(row, result)


def reconcile(*, sandbox: bool = False) -> None:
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
        work(upload_id, sandbox=sandbox)


def sweep_orphans() -> None:
    """Abort old multipart sessions left between storage creation and DB commit."""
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


def sweep_completed() -> None:
    """Retire unattached rows before deleting objects so reports cannot attach partial media."""
    database = engine("WORKER_DATABASE_URL")
    with database.connect() as db:
        eligible = (
            db.execute(text("SELECT id FROM public.expired_unattached_media()")).scalars().all()
        )
    for upload_id in eligible:
        with database.begin() as db:
            db.execute(text("SELECT public.retire_unattached_media(:id)"), {"id": upload_id})

    for _ in range(20):
        with database.begin() as db:
            next_delete = text("""
                SELECT id, office_id, provider_id FROM media_maintenance.pending_deletes
                WHERE retry_at <= now() ORDER BY retry_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
            """)
            pending = db.execute(next_delete).mappings().one_or_none()
            if pending is None:
                return
            original = storage.path(pending.office_id, pending.provider_id, pending.id)
            try:
                storage.client().delete_object(**original)
                for suffix in (".jpg", ".mp4"):
                    storage.client().delete_object(**storage.derivative(original, suffix))
            except (BotoCoreError, ClientError) as error:
                logger.warning("Media deletion retrying: %s", type(error).__name__)
                retry_delete = text("""
                    UPDATE media_maintenance.pending_deletes
                    SET retry_at = now() + interval '5 minutes' WHERE id = :id
                """)
                db.execute(retry_delete, {"id": pending.id})
            else:
                db.execute(
                    text("DELETE FROM media_maintenance.pending_deletes WHERE id = :id"),
                    {"id": pending.id},
                )


def poll_jobs() -> None:
    job = broker().brpop([JOBS], timeout=1)
    if job:
        upload_id = job[1]
        work(upload_id.decode() if isinstance(upload_id, bytes) else upload_id, sandbox=True)


def reconcile_deployed() -> None:
    reconcile(sandbox=True)


def main() -> None:
    intervals = {reconcile_deployed: 2, sweep_completed: 300, sweep_orphans: 300}
    deadlines = dict.fromkeys(intervals, 0.0)
    while True:
        for task, interval in intervals.items():
            if monotonic() >= deadlines[task]:
                try:
                    task()
                except DEPENDENCY_ERRORS as error:
                    logger.warning("Media %s recovering: %s", task.__name__, type(error).__name__)
                deadlines[task] = monotonic() + interval
        try:
            poll_jobs()
        except DEPENDENCY_ERRORS as error:
            logger.warning("Media jobs recovering: %s", type(error).__name__)
            sleep(1)


if __name__ == "__main__":
    main()
