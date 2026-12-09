"""Authorize uploads and persist storage-confirmed completion intent."""

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from sqlalchemy import insert, select, text, update
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import SQLAlchemyError

from tendr import storage
from tendr.contracts import (
    Attachment,
    CompletedPart,
    SignedUrl,
    Upload,
    UploadProgress,
    UploadRequest,
)
from tendr.db import lock
from tendr.media_formats import extension, media_format
from tendr.reports import attachment, office_patient
from tendr.schema import outbox, report_media, reports, uploads
from tendr.security import Actor, audit_action

UPLOAD_TTL = timedelta(hours=1)
MAX_IN_FLIGHT = 20


def create_upload(db: Connection, actor: Actor, data: UploadRequest) -> Upload:
    patient = office_patient(db, actor, data.patientId)
    file_format = media_format(data.filename)
    mime = data.contentType.partition(";")[0].strip().lower()
    if file_format is None or mime not in file_format.upload_types | {"", storage.ORIGINAL_TYPE}:
        raise HTTPException(422, "Upload filename or media type is not supported")
    lock(db, f"media-quota:{actor.id}")
    if db.execute(text("SELECT public.active_media_uploads()")).scalar_one() >= MAX_IN_FLIGHT:
        raise HTTPException(429, "Too many uploads in progress")
    upload_id = str(uuid4())
    expires = datetime.now(UTC) + UPLOAD_TTL
    location = storage.path(patient.office_id, actor.id, upload_id)
    lock(db, f"upload:{upload_id}")
    storage_id = storage.create(location, extension(data.filename))
    try:
        db.execute(
            insert(uploads).values(
                id=upload_id,
                provider_id=actor.id,
                office_id=patient.office_id,
                patient_id=data.patientId,
                filename=data.filename,
                size=data.size,
                storage_upload_id=storage_id,
                status="uploading",
                expires_at=expires,
                next_attempt_at=expires,
            )
        )
        audit_action(db, actor.id, patient.office_id, upload_id, "upload-created")
    except SQLAlchemyError:
        with suppress(BotoCoreError, ClientError):
            storage.abort(location, storage_id)
        raise
    return Upload(id=upload_id, partSize=storage.PART_SIZE)


def own_upload(db: Connection, actor: Actor, upload_id: str) -> RowMapping:
    row = (
        db.execute(
            select(uploads).where(
                uploads.c.id == upload_id,
                uploads.c.provider_id == actor.id,
                uploads.c.office_id == actor.office_id,
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Upload not found")
    office_patient(db, actor, row.patient_id)
    return row


def writable(row: RowMapping) -> None:
    if row.status != "uploading" or row.expires_at <= datetime.now(UTC):
        raise HTTPException(409, "Upload is no longer writable")


def part_count(size: int) -> int:
    return (size + storage.PART_SIZE - 1) // storage.PART_SIZE


def part_size(size: int, number: int) -> int:
    return min(storage.PART_SIZE, size - (number - 1) * storage.PART_SIZE)


def accepted_parts(row: RowMapping) -> list[storage.StoragePart]:
    location = storage.path(row.office_id, row.provider_id, row.id)
    try:
        parts = storage.parts(location, row.storage_upload_id)
    except ClientError as error:
        if storage.missing(error):
            raise HTTPException(409, "Multipart upload no longer exists") from None
        raise
    return sorted(
        (
            part
            for part in parts
            if (
                1 <= part["PartNumber"] <= part_count(row.size)
                and part["Size"] == part_size(row.size, part["PartNumber"])
                and part["ETag"]
            )
        ),
        key=lambda part: part["PartNumber"],
    )


def progress(db: Connection, actor: Actor, upload_id: str) -> UploadProgress:
    lock(db, f"upload:{upload_id}")
    row = own_upload(db, actor, upload_id)
    if row.status in {"failed", "abandoned"}:
        raise HTTPException(409, "Upload is no longer resumable")
    if row.completed_parts is None:
        writable(row)
        completed = accepted_parts(row)
    else:
        completed = row.completed_parts
    audit_action(db, actor.id, row.office_id, row.id, "upload-status-read")
    return UploadProgress(
        id=row.id,
        partSize=storage.PART_SIZE,
        completedParts=[
            CompletedPart(partNumber=item["PartNumber"], etag=item["ETag"]) for item in completed
        ],
    )


def sign(db: Connection, actor: Actor, upload_id: str, part_number: int) -> SignedUrl:
    lock(db, f"upload:{upload_id}")
    row = own_upload(db, actor, upload_id)
    writable(row)
    if part_number > part_count(row.size):
        raise HTTPException(422, "Part number exceeds declared upload")
    audit_action(db, actor.id, row.office_id, row.id, "upload-part-signed")
    return SignedUrl(
        url=storage.sign_part(
            storage.path(row.office_id, row.provider_id, row.id),
            row.storage_upload_id,
            part_number,
            part_size(row.size, part_number),
        )
    )


def complete_upload(db: Connection, actor: Actor, upload_id: str) -> Attachment:
    lock(db, f"upload:{upload_id}")
    row = own_upload(db, actor, upload_id)
    if row.status in {"processing", "ready"}:
        return attachment(row)
    writable(row)
    manifest = accepted_parts(row)
    if [part["PartNumber"] for part in manifest] != list(range(1, part_count(row.size) + 1)):
        raise HTTPException(409, "Some declared parts are missing or have the wrong size")
    db.execute(
        update(uploads)
        .where(uploads.c.id == row.id)
        .values(
            status="processing",
            completed_parts=manifest,
            next_attempt_at=datetime.now(UTC),
        )
    )
    db.execute(insert(outbox).inline().values(job_id=row.id))
    audit_action(db, actor.id, row.office_id, row.id, "upload-completion-requested")
    return attachment(row)


def playback(db: Connection, actor: Actor, attachment_id: str) -> SignedUrl:
    query = (
        select(uploads)
        .join(report_media, report_media.c.attachment_id == uploads.c.id)
        .join(
            reports,
            reports.c.id == report_media.c.report_id,
        )
        .where(uploads.c.id == attachment_id)
    )
    query = query.where(
        reports.c.office_id == actor.office_id, uploads.c.office_id == actor.office_id
    )
    if actor.role == "provider":
        query = query.where(reports.c.provider_id == actor.id, uploads.c.provider_id == actor.id)
    row = db.execute(query).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Attachment not found")
    if row.status != "ready":
        raise HTTPException(409, "Attachment is not ready")
    file_format = media_format(row.filename)
    if file_format is None:
        raise HTTPException(409, "Playback is unavailable")
    suffix = extension(row.filename)
    original = storage.path(row.office_id, row.provider_id, row.id)
    location = storage.derivative(original, file_format.output_extension)
    info = storage.head(location)
    if info is None and suffix == ".mp4":
        legacy = storage.head(original)
        if (
            legacy is not None
            and storage.original_extension(legacy) is None
            and legacy.get("ContentType") == storage.LEGACY_TYPE
            and legacy["ContentLength"] == row.size
        ):
            location, info = original, legacy
    if info is None or info.get("ContentType") != file_format.output_type:
        raise HTTPException(409, "Playback is unavailable")
    audit_action(db, actor.id, row.office_id, row.id, "playback-signed")
    return SignedUrl(url=storage.sign_playback(location))
