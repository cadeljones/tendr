"""Replace per-provider patient assignments with office-scoped access."""

from alembic import op

revision = "0005_office_patient_access"
down_revision = "0004_office"
branch_labels = None
depends_on = None

SQL = """
DROP FUNCTION public.office_assign_patient(text, text[]);
DROP FUNCTION public.office_create_patient(text);
DROP FUNCTION public.office_patients(text);
DROP POLICY assigned_patient ON public.patients;
DROP POLICY submit_report ON public.reports;
DROP POLICY create_upload ON public.uploads;
DROP POLICY change_own_upload ON public.uploads;
DROP TRIGGER office_directory_from_assignment ON public.assignments;
DROP FUNCTION public.office_directory_from_assignment();
DROP TABLE public.assignments;

GRANT SELECT ON public.office_patients TO tendr_api;
CREATE POLICY provider_office_directory ON public.office_patients FOR SELECT TO tendr_api
    USING (current_setting('tendr.role', true) = 'provider'
        AND office_id = current_setting('tendr.office_id', true));
CREATE POLICY office_patient ON public.patients FOR SELECT TO tendr_api
    USING (EXISTS (SELECT 1 FROM public.office_patients directory
                   WHERE directory.patient_id = patients.id));

CREATE POLICY submit_report ON public.reports FOR INSERT TO tendr_api
    WITH CHECK (provider_id = current_setting('tendr.user_id', true) AND EXISTS (
        SELECT 1 FROM public.office_patients directory WHERE directory.patient_id = reports.patient_id
            AND directory.office_id = reports.office_id
    ));
CREATE POLICY create_upload ON public.uploads FOR INSERT TO tendr_api
    WITH CHECK (provider_id = current_setting('tendr.user_id', true) AND EXISTS (
        SELECT 1 FROM public.office_patients directory WHERE directory.patient_id = uploads.patient_id
            AND directory.office_id = uploads.office_id
    ));
CREATE POLICY change_own_upload ON public.uploads FOR UPDATE TO tendr_api
    USING (provider_id = current_setting('tendr.user_id', true) AND EXISTS (
        SELECT 1 FROM public.office_patients directory WHERE directory.patient_id = uploads.patient_id
            AND directory.office_id = uploads.office_id
    ));

CREATE FUNCTION public.office_patients()
    RETURNS TABLE(id text, name text)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    office text := public.office_scope(false);
BEGIN
    RETURN QUERY SELECT p.id, p.name
        FROM public.office_patients entry JOIN public.patients p ON p.id = entry.patient_id
        WHERE entry.office_id = office ORDER BY p.name, p.id;
END
$$;

CREATE FUNCTION public.office_create_patient(patient_name text)
    RETURNS TABLE(id text, name text)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    office text := public.office_scope(true);
    patient text := gen_random_uuid()::text;
BEGIN
    IF patient_name IS NULL OR char_length(btrim(patient_name)) NOT BETWEEN 1 AND 200 THEN
        RAISE EXCEPTION USING ERRCODE = 'PT422';
    END IF;
    INSERT INTO public.patients (id, name) VALUES (patient, btrim(patient_name));
    INSERT INTO public.office_patients (office_id, patient_id) VALUES (office, patient);
    INSERT INTO public.audit (actor, office_id, target, action, outcome)
        VALUES (current_setting('tendr.user_id'), office, patient, 'patient-created', 'ok');
    RETURN QUERY SELECT patient, btrim(patient_name);
END
$$;

REVOKE ALL ON FUNCTION public.office_patients(), public.office_create_patient(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.office_patients(), public.office_create_patient(text) TO tendr_api;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(SQL)


def downgrade() -> None:
    raise RuntimeError("Restore a pre-upgrade backup to recover retired provider assignments.")
