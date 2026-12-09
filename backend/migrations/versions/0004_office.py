"""Office directory and account handoff. Docs: docs/decisions/0001-access.md."""

from alembic import op

revision = "0004_office"
down_revision = "0003_workflow"
branch_labels = None
depends_on = None

DIRECTORY = """
CREATE TABLE public.office_patients (
    office_id text REFERENCES public.offices (id),
    patient_id text REFERENCES public.patients (id),
    PRIMARY KEY (office_id, patient_id)
);
ALTER TABLE public.office_patients ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.office_patients FROM PUBLIC;

INSERT INTO public.office_patients (office_id, patient_id)
    SELECT DISTINCT office_id, patient_id FROM public.assignments;

CREATE FUNCTION public.office_directory_from_assignment() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO public.office_patients (office_id, patient_id)
    VALUES (NEW.office_id, NEW.patient_id) ON CONFLICT DO NOTHING;
    RETURN NEW;
END
$$;
REVOKE ALL ON FUNCTION public.office_directory_from_assignment() FROM PUBLIC;
CREATE TRIGGER office_directory_from_assignment
    AFTER INSERT OR UPDATE OF office_id, patient_id ON public.assignments
    FOR EACH ROW EXECUTE FUNCTION public.office_directory_from_assignment();
"""

ROUTINES = """
CREATE FUNCTION public.office_scope(writing boolean) RETURNS text
    LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    office text := current_setting('tendr.office_id', true);
    actor text := current_setting('tendr.user_id', true);
BEGIN
    IF current_setting('tendr.role', true) IS DISTINCT FROM 'triager' THEN
        RAISE EXCEPTION USING ERRCODE = 'PT403';
    END IF;

    IF writing THEN
        PERFORM 1 FROM public.offices o WHERE o.id = office AND o.active
            FOR NO KEY UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'PT403';
        END IF;
        PERFORM 1 FROM public.users u
            WHERE u.id = actor AND u.office_id = office AND u.active AND u.role = 'triager'
            FOR SHARE NOWAIT;
    ELSE
        PERFORM 1 FROM public.users u JOIN public.offices o ON o.id = u.office_id
            WHERE u.id = actor AND u.office_id = office AND u.active AND o.active
                AND u.role = 'triager';
    END IF;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'PT403';
    END IF;
    RETURN office;
END
$$;

CREATE FUNCTION public.office_staff()
    RETURNS TABLE(id text, username text, role text, active boolean)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    office text := public.office_scope(false);
BEGIN
    RETURN QUERY SELECT u.id, u.username, u.role, u.active FROM public.users u
        WHERE u.office_id = office ORDER BY u.username;
END
$$;

CREATE FUNCTION public.office_create_staff(account_name text, account_role text, credential text)
    RETURNS TABLE(id text, username text, role text, active boolean)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    office text := public.office_scope(true);
    account text := gen_random_uuid()::text;
BEGIN
    IF account_name IS NULL OR account_name !~ '^[a-z0-9][a-z0-9._-]{0,99}$'
        OR account_role IS NULL OR account_role NOT IN ('provider', 'triager')
        OR credential IS NULL OR NOT starts_with(credential, '$argon2id$') THEN
        RAISE EXCEPTION USING ERRCODE = 'PT422';
    END IF;
    INSERT INTO public.users (id, username, role, office_id, password_hash, temporary_until)
        VALUES (account, account_name, account_role, office, credential,
            clock_timestamp() + interval '24 hours');
    INSERT INTO public.audit (actor, office_id, target, action, outcome)
        VALUES (current_setting('tendr.user_id'), office, account, 'temporary-account-created', 'ok');
    RETURN QUERY SELECT account, account_name, account_role, true;
END
$$;

CREATE FUNCTION public.office_change_staff(account text, credential text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    office text := public.office_scope(true);
    existing record;
BEGIN
    SELECT u.* INTO existing FROM public.users u WHERE u.id = account AND u.office_id = office
        FOR UPDATE NOWAIT;
    IF NOT FOUND OR (credential IS NOT NULL AND NOT existing.active) THEN
        RAISE EXCEPTION USING ERRCODE = 'PT404';
    END IF;
    IF NOT existing.active THEN
        RETURN;
    END IF;
    IF existing.role = 'triager' AND existing.password_hash IS NOT NULL
        AND existing.temporary_until IS NULL AND NOT EXISTS (
        SELECT 1 FROM public.users u WHERE u.office_id = office AND u.id <> account
            AND u.role = 'triager' AND u.active AND u.password_hash IS NOT NULL
            AND u.temporary_until IS NULL AND (NOT u.demo OR existing.demo)
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'PT409';
    END IF;

    IF credential IS NULL THEN
        UPDATE public.users u SET active = false, password_hash = NULL, temporary_until = NULL
            WHERE u.id = account AND u.office_id = office;
    ELSE
        IF NOT starts_with(credential, '$argon2id$') THEN
            RAISE EXCEPTION USING ERRCODE = 'PT422';
        END IF;
        UPDATE public.users u SET password_hash = credential, demo = false,
            temporary_until = clock_timestamp() + interval '24 hours'
            WHERE u.id = account AND u.office_id = office;
    END IF;
    DELETE FROM public.sessions s WHERE s.user_id = account AND s.office_id = office;
    INSERT INTO public.audit (actor, office_id, target, action, outcome)
        VALUES (current_setting('tendr.user_id'), office, account,
            CASE WHEN credential IS NULL THEN 'account-revoked' ELSE 'temporary-password-reset' END,
            'ok');
END
$$;

CREATE FUNCTION public.office_patients(target text)
    RETURNS TABLE(id text, name text, "providerIds" text[])
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    office text := public.office_scope(false);
BEGIN
    RETURN QUERY SELECT p.id, p.name, ARRAY(
        SELECT a.provider_id FROM public.assignments a JOIN public.users u ON u.id = a.provider_id
        WHERE a.patient_id = p.id AND a.office_id = office AND a.active
            AND u.office_id = office AND u.role = 'provider' AND u.active
        ORDER BY a.provider_id
    ) FROM public.office_patients entry JOIN public.patients p ON p.id = entry.patient_id
        WHERE entry.office_id = office AND (target IS NULL OR p.id = target)
        ORDER BY p.name, p.id;
END
$$;

CREATE FUNCTION public.office_create_patient(patient_name text)
    RETURNS TABLE(id text, name text, "providerIds" text[])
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
    RETURN QUERY SELECT * FROM public.office_patients(patient);
END
$$;

CREATE FUNCTION public.office_assign_patient(patient text, providers text[])
    RETURNS TABLE(id text, name text, "providerIds" text[])
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    office text := public.office_scope(true);
    requested bigint;
    eligible bigint;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.office_patients entry
                   WHERE entry.office_id = office AND entry.patient_id = patient) THEN
        RAISE EXCEPTION USING ERRCODE = 'PT404';
    END IF;
    IF providers IS NULL OR array_position(providers, NULL) IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'PT422';
    END IF;
    SELECT count(DISTINCT provider_id) INTO requested FROM unnest(providers) AS provider_id;
    SELECT count(*) INTO eligible FROM (
        SELECT u.id FROM public.users u WHERE u.id = ANY(providers) AND u.office_id = office
            AND u.role = 'provider' AND u.active FOR SHARE NOWAIT
    ) matched;
    IF requested <> eligible THEN
        RAISE EXCEPTION USING ERRCODE = 'PT404';
    END IF;

    UPDATE public.assignments a SET active = false WHERE a.patient_id = patient
        AND a.office_id = office AND a.active AND NOT (a.provider_id = ANY(providers));
    INSERT INTO public.assignments AS a (provider_id, patient_id, office_id)
        SELECT DISTINCT provider_id, patient, office FROM unnest(providers) AS provider_id
        ON CONFLICT (provider_id, patient_id) DO UPDATE SET active = true
            WHERE a.office_id = office;
    GET DIAGNOSTICS eligible = ROW_COUNT;
    IF requested <> eligible THEN
        RAISE EXCEPTION USING ERRCODE = 'PT404';
    END IF;

    INSERT INTO public.audit (actor, office_id, target, action, outcome)
        VALUES (current_setting('tendr.user_id'), office, patient, 'patient-assignments-replaced', 'ok');
    RETURN QUERY SELECT * FROM public.office_patients(patient);
END
$$;
"""

ENDPOINTS = """public.office_staff(), public.office_create_staff(text, text, text),
    public.office_change_staff(text, text), public.office_patients(text),
    public.office_create_patient(text), public.office_assign_patient(text, text[])"""


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(DIRECTORY)
    connection.exec_driver_sql(ROUTINES)
    op.execute(f"REVOKE ALL ON FUNCTION {ENDPOINTS}, public.office_scope(boolean) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ENDPOINTS} TO tendr_api")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {ENDPOINTS}, public.office_scope(boolean)")
    op.execute("DROP TRIGGER office_directory_from_assignment ON public.assignments")
    op.execute("DROP FUNCTION public.office_directory_from_assignment()")
    op.execute("DROP TABLE public.office_patients")
