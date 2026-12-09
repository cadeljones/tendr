from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

offices = Table(
    "offices",
    metadata,
    Column("id", Text, primary_key=True),
    Column("active", Boolean, nullable=False, server_default=text("true")),
)
users = Table(
    "users",
    metadata,
    Column("id", Text, primary_key=True),
    Column("username", Text, nullable=False, unique=True),
    Column("office_id", ForeignKey("offices.id"), nullable=False),
    Column("role", Text, CheckConstraint("role IN ('provider', 'triager')"), nullable=False),
    Column("active", Boolean, nullable=False, server_default=text("true")),
    Column("password_hash", Text),
    Column("temporary_until", DateTime(timezone=True)),
    Column("demo", Boolean, nullable=False, server_default=text("false")),
)
sessions = Table(
    "sessions",
    metadata,
    Column("token_hash", Text, primary_key=True),
    Column("user_id", ForeignKey("users.id"), nullable=False, index=True),
    Column("office_id", ForeignKey("offices.id"), nullable=False),
    Column("role", Text, nullable=False),
    Column("csrf", Text, nullable=False),
    Column("setup", Boolean, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)
login_limits = Table(
    "login_limits",
    metadata,
    Column("rate_key", Text, primary_key=True),
    Column("attempts", Integer, nullable=False),
    Column("window_start", DateTime(timezone=True), nullable=False),
)
patients = Table(
    "patients",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
)
assignments = Table(
    "assignments",
    metadata,
    Column("provider_id", ForeignKey("users.id"), primary_key=True),
    Column("patient_id", ForeignKey("patients.id"), primary_key=True),
    Column("office_id", ForeignKey("offices.id"), nullable=False),
    Column("active", Boolean, nullable=False, server_default=text("true")),
)
reports = Table(
    "reports",
    metadata,
    Column("id", Text, primary_key=True),
    Column("provider_id", ForeignKey("users.id"), nullable=False),
    Column("office_id", ForeignKey("offices.id"), nullable=False),
    Column("patient_id", ForeignKey("patients.id"), nullable=False),
    Column("patient_name", Text, nullable=False),
    Column("version", Integer, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("request_hash", Text, nullable=False),
    Column("observations", Text, nullable=False),
    Column("vitals", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("provider_id", "office_id", "idempotency_key"),
    Index("reports_office_created", "office_id", "created_at"),
)
cases = Table(
    "cases",
    metadata,
    Column("report_id", ForeignKey("reports.id"), primary_key=True),
    Column("reviewed_version", Integer),
    Column("reviewed_attachment_ids", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("flag_reason", Text),
    Column("last_outreach", Text),
    Column("follow_up_outcome", Text),
    Column("dispositions", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("assignee_id", Text),
)
uploads = Table(
    "uploads",
    metadata,
    Column("id", Text, primary_key=True),
    Column("provider_id", ForeignKey("users.id"), nullable=False),
    Column("office_id", ForeignKey("offices.id"), nullable=False),
    Column("patient_id", ForeignKey("patients.id"), nullable=False),
    Column("filename", Text, nullable=False),
    Column("size", Integer, nullable=False),
    Column("storage_upload_id", Text),
    Column("completed_parts", JSONB),
    Column("status", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("next_attempt_at", DateTime(timezone=True), nullable=False),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    CheckConstraint("status IN ('uploading', 'processing', 'ready', 'failed', 'abandoned')"),
    Index("uploads_work_due", "status", "next_attempt_at"),
)
report_media = Table(
    "report_media",
    metadata,
    Column("report_id", ForeignKey("reports.id"), primary_key=True),
    Column("attachment_id", ForeignKey("uploads.id"), nullable=False, unique=True),
    Column("position", Integer, primary_key=True),
    UniqueConstraint("report_id", "attachment_id", name="report_media_report_attachment_key"),
)
report_versions = Table(
    "report_versions",
    metadata,
    Column("report_id", ForeignKey("reports.id"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("idempotency_key", Text),
    Column("request_hash", Text),
    Column("observations", Text, nullable=False),
    Column("vitals", JSONB, nullable=False),
    UniqueConstraint("report_id", "idempotency_key", name="report_versions_report_key"),
)
report_version_media = Table(
    "report_version_media",
    metadata,
    Column("report_id", Text, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("attachment_id", Text, nullable=False),
    Column("status", Text, nullable=False),
    ForeignKeyConstraint(
        ["report_id", "version"], ["report_versions.report_id", "report_versions.version"]
    ),
    ForeignKeyConstraint(
        ["report_id", "attachment_id"], ["report_media.report_id", "report_media.attachment_id"]
    ),
    UniqueConstraint(
        "report_id", "version", "attachment_id", name="report_version_media_attachment_key"
    ),
)
case_history = Table(
    "case_history",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("report_id", Text, nullable=False),
    Column("version", Integer, nullable=False),
    Column("kind", Text, nullable=False),
    Column("actor", Text, nullable=False),
    Column("actor_name", Text, nullable=False),
    Column(
        "occurred_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.clock_timestamp(),
    ),
    Column("outcome", Text),
    Column("ready_attachment_ids", JSONB),
    Column("attachment_id", Text),
    ForeignKeyConstraint(
        ["report_id", "version"], ["report_versions.report_id", "report_versions.version"]
    ),
    Index("case_history_report_id", "report_id", "id"),
)
audit = Table(
    "audit",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("actor", Text, nullable=False),
    Column("office_id", Text),
    Column("target", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("outcome", Text, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
outbox = Table(
    "outbox",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("office_id", Text),
    Column("provider_id", Text),
    Column("job_id", Text),
    Column("sent_at", DateTime(timezone=True)),
    Index("outbox_unsent", "id", postgresql_where=text("sent_at IS NULL")),
)
