"""Immutable submission and review snapshots. Docs: docs/decisions/0002-workflow-and-delivery.md."""

from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import case, func, insert, select, tuple_, update
from sqlalchemy.engine import Connection, RowMapping

from tendr.contracts import (
    Amendment,
    Attachment,
    Claim,
    DisposeMedia,
    Flag,
    FollowUp,
    HistoryEntry,
    Outreach,
    Patient,
    Report,
    Review,
    Submission,
)
from tendr.db import lock
from tendr.media_formats import media_format
from tendr.office_schema import office_patients
from tendr.schema import (
    case_history,
    cases,
    outbox,
    patients,
    report_media,
    report_version_media,
    report_versions,
    reports,
    uploads,
)
from tendr.security import Actor, audit_action, digest


def patient_list(db: Connection, actor: Actor) -> list[Patient]:
    rows = db.execute(
        select(patients)
        .join(office_patients)
        .where(office_patients.c.office_id == actor.office_id)
        .order_by(patients.c.name)
    ).mappings()
    return [Patient(id=row.id, name=row.name) for row in rows]


def office_patient(db: Connection, actor: Actor, patient_id: str) -> RowMapping:
    row = (
        db.execute(
            select(patients.c.name, office_patients.c.office_id)
            .join(office_patients)
            .where(
                patients.c.id == patient_id,
                office_patients.c.office_id == actor.office_id,
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "Patient not found")
    return row


def attachment(row: RowMapping, disposition_reason: str | None = None) -> Attachment:
    status = "pending" if row.status in {"uploading", "processing"} else row.status
    file_format = media_format(row.filename)
    kind = "image" if file_format and file_format.output_type == "image/jpeg" else "video"
    return Attachment(
        id=row.id,
        filename=row.filename,
        status=status,
        kind=kind,
        dispositionReason=disposition_reason,
    )


def media_for(db: Connection, versions: list[tuple[str, int]]):
    """Read live readiness for immutable membership. Docs: docs/domains/visit.md#amend-a-report."""
    membership = report_version_media.c
    return db.execute(
        select(
            membership.report_id,
            membership.version,
            uploads.c.id,
            uploads.c.filename,
            uploads.c.status,
        )
        .join(uploads, uploads.c.id == membership.attachment_id)
        .where(tuple_(membership.report_id, membership.version).in_(versions))
        .order_by(membership.position)
    ).mappings()


def history_for(db: Connection, versions: list[tuple[str, int]]) -> dict[str, list[HistoryEntry]]:
    history: dict[str, list[HistoryEntry]] = {report_id: [] for report_id, _ in versions}
    current = dict(versions)
    for row in db.execute(
        select(case_history)
        .where(case_history.c.report_id.in_(current))
        .order_by(case_history.c.report_id, case_history.c.id)
    ).mappings():
        if row.version <= current[row.report_id]:
            history[row.report_id].append(
                HistoryEntry(
                    kind=row.kind,
                    actor=row.actor_name,
                    occurredAt=row.occurred_at,
                    outcome=row.outcome,
                )
            )
    return history


def report_query(actor: Actor):
    updated_at = (
        select(report_versions.c.published_at)
        .select_from(report_versions)
        .where(
            report_versions.c.report_id == reports.c.id,
            report_versions.c.version == reports.c.version,
        )
        .scalar_subquery()
        .label("updated_at")
    )
    if actor.role == "provider":
        return select(reports, updated_at).where(
            reports.c.provider_id == actor.id,
            reports.c.office_id == actor.office_id,
        )
    return (
        select(
            reports,
            updated_at,
            cases,
            func.workflow_assignee(cases.c.assignee_id, False).label("assignee_username"),
        )
        .join(cases)
        .where(reports.c.office_id == actor.office_id)
    )


def render_report(
    row: RowMapping, media: list[Attachment], history: list[HistoryEntry] | None = None
) -> Report:
    return Report(
        id=row.id,
        version=row.version,
        patientId=row.patient_id,
        patientName=row.patient_name,
        submittedAt=row.created_at,
        updatedAt=row.updated_at,
        observations=row.observations,
        vitals=row.vitals,
        attachments=media,
        reviewedVersion=row.get("reviewed_version"),
        reviewedAttachmentIds=row.get("reviewed_attachment_ids", []),
        flagReason=row.get("flag_reason"),
        lastOutreach=row.get("last_outreach"),
        followUpOutcome=row.get("follow_up_outcome"),
        assigneeId=row.get("assignee_id"),
        assigneeUsername=row.get("assignee_username"),
        history=history or [],
    )


def list_reports(db: Connection, actor: Actor, *, offset: int, limit: int) -> list[Report]:
    """Audit the page rather than each row. Docs: docs/domains/visit.md#report-lists."""
    query = report_query(actor)
    if actor.role == "triager":
        # High-risk open cases must reach the first page even if they are older.
        query = query.order_by(
            case(
                (cases.c.follow_up_outcome.is_not(None), 2),
                (cases.c.flag_reason.is_not(None), 0),
                else_=1,
            )
        )
    rows = (
        db.execute(
            query.order_by(reports.c.created_at.desc(), reports.c.id.desc())
            .offset(offset)
            .limit(limit)
        )
        .mappings()
        .all()
    )
    target = "own-reports" if actor.role == "provider" else "office-reports"
    audit_action(db, actor.id, actor.office_id, target, "report-list-read", f"count={len(rows)}")
    if not rows:
        return []
    versions = [(row.id, row.version) for row in rows]
    media: dict[str, list[Attachment]] = {report_id: [] for report_id, _ in versions}
    dispositions = {row.id: row.get("dispositions", {}) for row in rows}
    for item in media_for(db, versions):
        media[item.report_id].append(attachment(item, dispositions[item.report_id].get(item.id)))
    history = history_for(db, versions) if actor.role == "triager" else {}
    return [render_report(row, media[row.id], history.get(row.id)) for row in rows]


def require_report(db: Connection, actor: Actor, report_id: str) -> RowMapping:
    row = db.execute(report_query(actor).where(reports.c.id == report_id)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Report not found")
    return row


def get_report(db: Connection, actor: Actor, report_id: str, *, read=False) -> Report:
    row = require_report(db, actor, report_id)
    if read:
        audit_action(db, actor.id, row.office_id, report_id, "report-read")
    versions = [(report_id, row.version)]
    history = history_for(db, versions)[report_id] if actor.role == "triager" else None
    dispositions = row.get("dispositions", {})
    media = [attachment(item, dispositions.get(item.id)) for item in media_for(db, versions)]
    return render_report(row, media, history)


def snapshots(db: Connection, report_id: str, current: int, *, exact: bool = False) -> list[Report]:
    version = report_versions.c.version
    rows = (
        db.execute(
            select(
                reports.c.id,
                reports.c.patient_id,
                reports.c.patient_name,
                reports.c.created_at,
                report_versions.c.published_at.label("updated_at"),
                version,
                report_versions.c.observations,
                report_versions.c.vitals,
            )
            .join(report_versions)
            .where(reports.c.id == report_id, version == current if exact else version <= current)
            .order_by(version)
        )
        .mappings()
        .all()
    )
    media: dict[int, list[Attachment]] = {row.version: [] for row in rows}
    for item in media_for(db, [(report_id, number) for number in media]):
        media[item.version].append(attachment(item))
    return [render_report(row, media[row.version]) for row in rows]


def list_versions(db: Connection, actor: Actor, report_id: str) -> list[Report]:
    row = require_report(db, actor, report_id)
    audit_action(db, actor.id, row.office_id, report_id, "report-versions-read")
    return snapshots(db, report_id, row.version)


def publish(db: Connection, row: RowMapping, data: Submission | Amendment) -> None:
    """Publish declarations without changing earlier versions. Docs: docs/decisions/0002-workflow-and-delivery.md."""
    for media_id in sorted(data.attachmentIds):
        lock(db, f"upload:{media_id}")
    selected = {
        item.id: item
        for item in db.execute(
            select(uploads.c.id, uploads.c.size, report_media.c.report_id)
            .outerjoin(report_media, report_media.c.attachment_id == uploads.c.id)
            .where(
                uploads.c.id.in_(data.attachmentIds),
                uploads.c.provider_id == row.provider_id,
                uploads.c.office_id == row.office_id,
                uploads.c.patient_id == row.patient_id,
            )
        ).mappings()
    }
    if len(selected) != len(data.attachmentIds) or any(
        item.report_id not in (None, row.id) for item in selected.values()
    ):
        raise HTTPException(404, "Attachment not found or already submitted")
    if sum(item.size for item in selected.values()) > 128 * 1024 * 1024:
        raise HTTPException(422, "Attachments exceed the 128 MiB report limit")

    new_ids = [media_id for media_id in data.attachmentIds if selected[media_id].report_id is None]
    if new_ids:
        start = db.execute(
            select(func.coalesce(func.max(report_media.c.position), -1) + 1).where(
                report_media.c.report_id == row.id
            )
        ).scalar_one()
        db.execute(
            insert(report_media),
            [
                {"report_id": row.id, "attachment_id": media_id, "position": position}
                for position, media_id in enumerate(new_ids, start)
            ],
        )

    content = {
        "version": row.version + 1,
        "observations": data.observations,
        "vitals": data.vitals.model_dump(),
    }
    is_amendment = isinstance(data, Amendment)
    db.execute(
        insert(report_versions).values(
            report_id=row.id,
            **content,
            idempotency_key=data.idempotencyKey if is_amendment else None,
            request_hash=digest(data.model_dump_json()) if is_amendment else None,
        )
    )
    if data.attachmentIds:
        db.execute(
            insert(report_version_media),
            [
                {
                    "report_id": row.id,
                    "version": content["version"],
                    "position": position,
                    "attachment_id": media_id,
                }
                for position, media_id in enumerate(data.attachmentIds)
            ],
        )
    db.execute(update(reports).where(reports.c.id == row.id).values(**content))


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
        current = get_report(db, actor, previous.id, read=True)
        return current if current.version == 1 else snapshots(db, previous.id, 1, exact=True)[0]
    patient = office_patient(db, actor, data.patientId)
    report_id = str(uuid4())
    db.execute(
        insert(reports).values(
            id=report_id,
            provider_id=actor.id,
            office_id=patient.office_id,
            patient_id=data.patientId,
            patient_name=patient.name,
            version=0,
            idempotency_key=data.idempotencyKey,
            request_hash=request_hash,
            observations=data.observations,
            vitals=data.vitals.model_dump(),
        )
    )
    db.execute(insert(cases).values(report_id=report_id))
    publish(db, require_report(db, actor, report_id), data)
    audit_action(db, actor.id, patient.office_id, report_id, "report-submitted")
    db.execute(insert(outbox).inline().values(office_id=patient.office_id, provider_id=actor.id))
    return get_report(db, actor, report_id)


def amend(db: Connection, actor: Actor, report_id: str, data: Amendment) -> Report:
    lock(db, f"report:{report_id}")
    row = require_report(db, actor, report_id)
    previous = db.execute(
        select(report_versions.c.version, report_versions.c.request_hash).where(
            report_versions.c.report_id == report_id,
            report_versions.c.idempotency_key == data.idempotencyKey,
        )
    ).one_or_none()
    if previous:
        if previous.request_hash != digest(data.model_dump_json()):
            raise HTTPException(409, "Idempotency key already used for different data")
        audit_action(db, actor.id, row.office_id, report_id, "report-read")
        return snapshots(db, report_id, previous.version, exact=True)[0]
    if row.version != data.baseVersion:
        raise HTTPException(409, "Report changed; reload before amending")
    publish(db, row, data)
    audit_action(db, actor.id, row.office_id, report_id, "report-amended")
    db.execute(insert(outbox).inline().values(office_id=row.office_id, provider_id=actor.id))
    return snapshots(db, report_id, row.version + 1, exact=True)[0]


def claim(db: Connection, actor: Actor, report_id: str, action: Claim) -> Report:
    lock(db, f"report:{report_id}")
    row = require_report(db, actor, report_id)
    if row.assignee_id != action.expectedAssigneeId:
        raise HTTPException(409, "Case assignee changed; reload before assigning")
    assignee = None
    if action.assigneeId is not None:
        assignee = db.scalar(select(func.workflow_assignee(action.assigneeId, True)))
        if assignee is None:
            raise HTTPException(404, "Active office triager not found")
    if row.assignee_id != action.assigneeId:
        db.execute(
            update(cases)
            .where(cases.c.report_id == report_id)
            .values(assignee_id=action.assigneeId)
        )
        record_action(db, actor, row, "case-claimed" if assignee else "case-released", assignee)
    return get_report(db, actor, report_id)


def record_action(
    db: Connection,
    actor: Actor,
    row: RowMapping,
    event: str,
    outcome: str | None,
    *,
    attachment_id: str | None = None,
    ready_ids: list[str] | None = None,
) -> None:
    db.execute(
        insert(case_history)
        .inline()
        .values(
            report_id=row.id,
            version=row.version,
            kind=event,
            actor=actor.id,
            actor_name=actor.username,
            outcome=outcome,
            attachment_id=attachment_id,
            ready_attachment_ids=ready_ids,
        )
    )
    audit_action(db, actor.id, actor.office_id, attachment_id or row.id, event)
    db.execute(insert(outbox).inline().values(office_id=actor.office_id))


def act(
    db: Connection,
    actor: Actor,
    report_id: str,
    action: Review | Flag | Outreach | FollowUp | DisposeMedia,
) -> Report:
    """Act on the latest case. Docs: docs/domains/visit.md#review-and-follow-up."""
    lock(db, f"report:{report_id}")
    row = require_report(db, actor, report_id)
    versions = [(report_id, row.version)]
    media = {}
    if isinstance(action, (Review, FollowUp, DisposeMedia)):
        for media_id in sorted(item.id for item in media_for(db, versions)):
            lock(db, f"upload:{media_id}")
        media = {item.id: item.status for item in media_for(db, versions)}
    ready = {media_id for media_id, status in media.items() if status == "ready"}
    attachment_id = None
    ready_ids = None
    match action:
        case Review():
            if action.version != row.version or sorted(action.readyAttachmentIds) != sorted(ready):
                raise HTTPException(
                    409, "Report or ready attachments changed; reload before reviewing"
                )
            values = {"reviewed_version": row.version, "reviewed_attachment_ids": sorted(ready)}
            event = "report-reviewed"
            outcome = f"Version {row.version}"
            ready_ids = sorted(ready)
        case Flag():
            values = {"flag_reason": action.reason}
            event = "report-flagged"
            outcome = action.reason
        case Outreach():
            values = {"last_outreach": action.outcome}
            event = "outreach-recorded"
            outcome = action.outcome
        case FollowUp():
            if row.version != (action.version if action.version is not None else 1):
                raise HTTPException(409, "Report changed; reload before recording follow-up")
            if row.reviewed_version != row.version or set(row.reviewed_attachment_ids) != ready:
                raise HTTPException(409, "Review the current report and ready attachments first")
            if set(media) - ready - row.dispositions.keys():
                raise HTTPException(
                    409, "Wait for pending attachments or dispose of unavailable media"
                )
            values = {"follow_up_outcome": action.outcome}
            event = "follow-up-recorded"
            outcome = action.outcome
        case DisposeMedia():
            status = media.get(action.attachmentId)
            if status is None:
                raise HTTPException(404, "Attachment not found")
            if status not in {"failed", "abandoned"}:
                raise HTTPException(409, "Only failed or abandoned media can be disposed")
            values = {"dispositions": row.dispositions | {action.attachmentId: action.reason}}
            attachment_id = action.attachmentId
            event = "media-disposed"
            outcome = action.reason
    db.execute(update(cases).where(cases.c.report_id == report_id).values(**values))
    record_action(db, actor, row, event, outcome, attachment_id=attachment_id, ready_ids=ready_ids)
    return get_report(db, actor, report_id)
