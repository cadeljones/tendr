"""Read live attachment readiness in report history and timestamp each publication."""

from alembic import op

revision = "0007_history_ready"
down_revision = "0006_media_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.report_versions ADD COLUMN published_at TIMESTAMPTZ;
        WITH amendments AS (
            SELECT r.id AS report_id, a.occurred_at,
                row_number() OVER (PARTITION BY r.id ORDER BY a.id) + 1 AS version
            FROM public.audit a
            JOIN public.reports r ON r.id = a.target AND r.office_id = a.office_id
            WHERE a.action = 'report-amended' AND a.outcome = 'ok'
        ), version_times AS (
            SELECT v.report_id, v.version, coalesce(a.occurred_at, r.created_at) AS published_at
            FROM public.report_versions v
            JOIN public.reports r ON r.id = v.report_id
            LEFT JOIN amendments a ON a.report_id = v.report_id AND a.version = v.version
        )
        UPDATE public.report_versions v SET published_at = t.published_at
        FROM version_times t WHERE v.report_id = t.report_id AND v.version = t.version;
        ALTER TABLE public.report_versions ALTER COLUMN published_at SET DEFAULT now(),
            ALTER COLUMN published_at SET NOT NULL;
        ALTER TABLE public.report_version_media DROP COLUMN status;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE public.report_version_media ADD COLUMN status TEXT;
        UPDATE public.report_version_media m SET status = u.status
        FROM public.uploads u WHERE u.id = m.attachment_id;
        ALTER TABLE public.report_version_media ALTER COLUMN status SET NOT NULL;
        ALTER TABLE public.report_versions DROP COLUMN published_at;
    """)
