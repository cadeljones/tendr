"""Immutable submission and review snapshots. Docs: docs/decisions/0002-workflow-and-delivery.md."""

from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection, RowMapping

from tendr.contracts import (
    Attachment,
    DisposeMedia,
    Flag,
    FollowUp,
    Outreach,
    Patient,
    Report,
    Review,
    Submission,
)
from tendr.db import lock
from tendr.schema import assignments, cases, outbox, patients, report_media, reports, uploads
from tendr.security import Actor, audit_action, digest


def patient_list(db: Connection, actor: Actor) -> list[Patient]:
    rows = db.execute(
        select(patients)
        .join(assignments)
        .where(
            assignments.c.provider_id == actor.id,
            assignments.c.office_id == actor.office_id,
            assignments.c.active.is_(True),
        )
        .order_by(patients.c.name)
    ).mappings()
    return [Patient(id=row.id, name=row.name) for row in rows]


def assignment(db: Connection, actor: Actor, patient_id: str) -> RowMapping:
    row = (
        db.execute(
            select(patients.c.name, assignments.c.office_id)
            .join(assignments)
            .where(
                patients.c.id == patient_id,
                assignments.c.provider_id == actor.id,
                assignments.c.office_id == actor.office_id,
                assignments.c.active.is_(True),
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Patient not found")
    return row


def attachment(row: RowMapping) -> Attachment:
    status = "pending" if row.status in {"uploading", "processing"} else row.status
    return Attachment(id=row.id, filename=row.filename, status=status)


def media_for(db: Connection, report_ids: list[str]):
    return db.execute(
        select(report_media.c.report_id, uploads.c.id, uploads.c.filename, uploads.c.status)
        .join(uploads)
        .where(
            report_media.c.report_id.in_(report_ids),
        )
        .order_by(report_media.c.position)
    ).mappings()


def report_query(actor: Actor):
    if actor.role == "provider":
        return select(reports).where(
            reports.c.provider_id == actor.id,
            reports.c.office_id == actor.office_id,
        )
    return select(reports, cases).join(cases).where(reports.c.office_id == actor.office_id)


def render_report(row: RowMapping, media: list[Attachment]) -> Report:
    return Report(
        id=row.id,
        version=row.version,
        patientName=row.patient_name,
        observations=row.observations,
        vitals=row.vitals,
        attachments=media,
        reviewedVersion=row.get("reviewed_version"),
        reviewedAttachmentIds=row.get("reviewed_attachment_ids", []),
        flagReason=row.get("flag_reason"),
        lastOutreach=row.get("last_outreach"),
        followUpOutcome=row.get("follow_up_outcome"),
    )


def list_reports(db: Connection, actor: Actor) -> list[Report]:
    rows = db.execute(report_query(actor).order_by(reports.c.created_at.desc())).mappings().all()
    media: dict[str, list[Attachment]] = {row.id: [] for row in rows}
    if media:
        for item in media_for(db, list(media)):
            media[item.report_id].append(attachment(item))
    for row in rows:
        audit_action(db, actor.id, row.office_id, row.id, "report-read")
    return [render_report(row, media[row.id]) for row in rows]


def get_report(db: Connection, actor: Actor, report_id: str, *, read=False) -> Report:
    row = db.execute(report_query(actor).where(reports.c.id == report_id)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Report not found")
    if read:
        audit_action(db, actor.id, row.office_id, report_id, "report-read")
    return render_report(row, [attachment(item) for item in media_for(db, [report_id])])


def submit(db: Connection, actor: Actor, data: Submission) -> Report:
    lock(db, f"submit:{actor.id}:{actor.office_id}:{data.idempotencyKey}")
    request_hash = digest(data.model_dump_json())
    previous = db.execute(
        select(reports.c.id, reports.c.request_hash).where(
            reports.c.provider_id == actor.id,
            reports.c.office_id == actor.office_id,
            reports.c.idempotency_key == data.idempotencyKey,
        )
    ).one_or_none()
    if previous:
        if previous.request_hash != request_hash:
            raise HTTPException(409, "Idempotency key already used for different data")
        return get_report(db, actor, previous.id, read=True)
    assigned = assignment(db, actor, data.patientId)
    for media_id in sorted(data.attachmentIds):
        lock(db, f"upload:{media_id}")
        matching = db.execute(
            select(uploads.c.id).where(
                uploads.c.id == media_id,
                uploads.c.patient_id == data.patientId,
                uploads.c.provider_id == actor.id,
                uploads.c.office_id == assigned.office_id,
                ~select(report_media.c.attachment_id)
                .where(
                    report_media.c.attachment_id == uploads.c.id,
                )
                .exists(),
            )
        ).scalar_one_or_none()
        if not matching:
            raise HTTPException(404, "Attachment not found or already submitted")
    report_id = str(uuid4())
    db.execute(
        insert(reports).values(
            id=report_id,
            provider_id=actor.id,
            office_id=assigned.office_id,
            patient_id=data.patientId,
            patient_name=assigned.name,
            version=1,
            idempotency_key=data.idempotencyKey,
            request_hash=request_hash,
            observations=data.observations,
            vitals=data.vitals.model_dump(),
        )
    )
    db.execute(insert(cases).values(report_id=report_id))
    if data.attachmentIds:
        db.execute(
            insert(report_media),
            [
                {"report_id": report_id, "attachment_id": media_id, "position": position}
                for position, media_id in enumerate(data.attachmentIds)
            ],
        )
    audit_action(db, actor.id, assigned.office_id, report_id, "report-submitted")
    db.execute(insert(outbox).inline().values(office_id=assigned.office_id, provider_id=actor.id))
    return get_report(db, actor, report_id)


def act(
    db: Connection,
    actor: Actor,
    report_id: str,
    action: Review | Flag | Outreach | FollowUp | DisposeMedia,
) -> Report:
    row = (
        db.execute(report_query(actor).where(reports.c.id == report_id).with_for_update(of=cases))
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Report not found")
    for media_id in sorted(item.id for item in media_for(db, [report_id])):
        lock(db, f"upload:{media_id}")
    media = {item.id: item.status for item in media_for(db, [report_id])}
    ready = {media_id for media_id, status in media.items() if status == "ready"}
    target = report_id
    match action:
        case Review():
            if action.version != row.version or sorted(action.readyAttachmentIds) != sorted(ready):
                raise HTTPException(
                    409, "Report or ready attachments changed; reload before reviewing"
                )
            values = {"reviewed_version": row.version, "reviewed_attachment_ids": sorted(ready)}
            event = "report-reviewed"
        case Flag():
            values = {"flag_reason": action.reason}
            event = "report-flagged"
        case Outreach():
            values = {"last_outreach": action.outcome}
            event = "outreach-recorded"
        case FollowUp():
            if row.reviewed_version != row.version or set(row.reviewed_attachment_ids) != ready:
                raise HTTPException(409, "Review the current report and ready attachments first")
            if set(media) - ready - row.dispositions.keys():
                raise HTTPException(
                    409, "Wait for pending attachments or dispose of unavailable media"
                )
            values = {"follow_up_outcome": action.outcome}
            event = "follow-up-recorded"
        case DisposeMedia():
            status = media.get(action.attachmentId)
            if status is None:
                raise HTTPException(404, "Attachment not found")
            if status not in {"failed", "abandoned"}:
                raise HTTPException(409, "Only failed or abandoned media can be disposed")
            values = {"dispositions": row.dispositions | {action.attachmentId: action.reason}}
            target = action.attachmentId
            event = "media-disposed"
    db.execute(update(cases).where(cases.c.report_id == report_id).values(**values))
    audit_action(db, actor.id, actor.office_id, target, event)
    db.execute(insert(outbox).inline().values(office_id=actor.office_id))
    return get_report(db, actor, report_id)
