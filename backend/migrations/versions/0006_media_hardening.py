"""Bound active uploads and retire unattached terminal media after seven days."""

from alembic import op

revision = "0006_media_hardening"
down_revision = "0005_office_patient_access"
branch_labels = None
depends_on = None

SQL = """
CREATE SCHEMA media_maintenance;
REVOKE ALL ON SCHEMA media_maintenance FROM PUBLIC;
CREATE TABLE media_maintenance.pending_deletes (
    id text PRIMARY KEY,
    office_id text NOT NULL,
    provider_id text NOT NULL,
    retry_at timestamptz NOT NULL DEFAULT now()
);
GRANT USAGE ON SCHEMA media_maintenance TO tendr_worker;
GRANT SELECT, UPDATE (retry_at), DELETE ON media_maintenance.pending_deletes TO tendr_worker;

CREATE FUNCTION public.active_media_uploads() RETURNS bigint
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT count(*) FROM public.uploads
    WHERE current_setting('tendr.role', true) = 'provider'
      AND provider_id = current_setting('tendr.user_id', true)
      AND (status = 'processing' OR (status = 'uploading' AND expires_at > now()));
$$;

CREATE FUNCTION public.expired_unattached_media() RETURNS TABLE(id text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id FROM public.uploads u
    WHERE u.status IN ('ready', 'failed', 'abandoned')
      AND u.next_attempt_at <= now() - interval '168 hours'
      AND NOT EXISTS (SELECT 1 FROM public.report_media rm WHERE rm.attachment_id = u.id)
    ORDER BY u.next_attempt_at, u.id LIMIT 20;
$$;

CREATE FUNCTION public.retire_unattached_media(upload_id text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('upload:' || upload_id, 0));
    WITH retired AS (
        DELETE FROM public.uploads u WHERE u.id = upload_id
          AND u.status IN ('ready', 'failed', 'abandoned')
          AND u.next_attempt_at <= now() - interval '168 hours'
          AND NOT EXISTS (SELECT 1 FROM public.report_media rm WHERE rm.attachment_id = u.id)
        RETURNING u.id, u.office_id, u.provider_id
    )
    INSERT INTO media_maintenance.pending_deletes (id, office_id, provider_id)
        SELECT id, office_id, provider_id FROM retired;
END
$$;

REVOKE ALL ON FUNCTION public.active_media_uploads(), public.expired_unattached_media(),
    public.retire_unattached_media(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.active_media_uploads() TO tendr_api;
GRANT EXECUTE ON FUNCTION public.expired_unattached_media(), public.retire_unattached_media(text)
    TO tendr_worker;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(SQL)


def downgrade() -> None:
    raise RuntimeError("Restore a pre-upgrade backup to recover retired media.")
