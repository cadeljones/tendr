"""Validate media without transcoding. Docs: docs/decisions/0002-workflow-and-delivery.md."""

import json
import logging
import subprocess
from contextlib import closing
from datetime import UTC, datetime, timedelta
from tempfile import NamedTemporaryFile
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


def verify_mp4(filename: str) -> bool:
    with open(filename, "rb") as media:
        if media.read(12)[4:8] != b"ftyp":
            return False
    try:
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-f",
                "mov",
                "-show_entries",
                "format=duration:stream=codec_type,codec_name,pix_fmt,width,height",
                "-of",
                "json",
                filename,
            ],
            capture_output=True,
            check=True,
            timeout=10,
        )
        metadata = json.loads(probe.stdout)
        streams = metadata["streams"]
        video = [item for item in streams if item["codec_type"] == "video"]
        audio = [item for item in streams if item["codec_type"] == "audio"]
        if (
            len(video) != 1
            or len(audio) > 1
            or len(streams) != len(video) + len(audio)
            or any(item["codec_name"] != "aac" for item in audio)
            or not (0 < float(metadata["format"]["duration"]) <= 120)
        ):
            return False
        track = video[0]
        if (
            track["codec_name"] != "h264"
            or track["pix_fmt"] != "yuv420p"
            or not (0 < track["width"] <= 1920 and 0 < track["height"] <= 1920)
        ):
            return False
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                "-protocol_whitelist",
                "file",
                "-threads",
                "2",
                "-f",
                "mov",
                "-i",
                filename,
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-f",
                "null",
                "-",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=45,
        )
    except (
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
        ValueError,
        KeyError,
        TypeError,
    ):
        return False
    return True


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
    info = storage.head(location)
    if info is None:
        storage.complete(location, row.storage_upload_id, row.completed_parts)
        info = storage.head(location)
        if info is None:
            return "retry"
    if info["ContentLength"] != row.size or info["ContentType"] != "video/mp4":
        return "failed"
    stored = storage.client().get_object(**location)
    with closing(stored["Body"]) as body, NamedTemporaryFile(suffix=".mp4") as media:
        remaining = row.size
        started = monotonic()
        for chunk in body.iter_chunks(256 * 1024):
            if monotonic() - started > 60:
                return "retry"
            remaining -= len(chunk)
            if remaining < 0:
                return "failed"
            media.write(chunk)
        media.flush()
        return "ready" if remaining == 0 and verify_mp4(media.name) else "failed"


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
