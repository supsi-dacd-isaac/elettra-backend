-- Expand global-supervisor storage without changing any existing row.
-- Existing affiliated supervisors remain valid until the later coordinated cutover.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

ALTER TABLE public.users ALTER COLUMN company_id DROP NOT NULL;
ALTER TABLE public.auth_sessions ALTER COLUMN agency_id_at_login DROP NOT NULL;
ALTER TABLE public.auth_sessions ALTER COLUMN agency_name_at_login DROP NOT NULL;
ALTER TABLE public.auth_sessions ADD COLUMN IF NOT EXISTS role_at_login text;

DO $checks$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='public.users'::regclass AND conname='users_agency_check') THEN
        ALTER TABLE public.users ADD CONSTRAINT users_agency_check CHECK (role = 'supervisor' OR company_id IS NOT NULL);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='public.auth_sessions'::regclass AND conname='auth_sessions_role_check') THEN
        ALTER TABLE public.auth_sessions ADD CONSTRAINT auth_sessions_role_check CHECK (role_at_login IS NULL OR role_at_login = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text, 'supervisor'::text]));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='public.auth_sessions'::regclass AND conname='auth_sessions_agency_context_check') THEN
        ALTER TABLE public.auth_sessions ADD CONSTRAINT auth_sessions_agency_context_check CHECK (((role_at_login IS NULL OR role_at_login = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text])) AND agency_id_at_login IS NOT NULL AND agency_name_at_login IS NOT NULL) OR (role_at_login IS NOT NULL AND role_at_login = 'supervisor' AND agency_id_at_login IS NULL AND agency_name_at_login IS NULL));
    END IF;
END;
$checks$;
ALTER TABLE public.auth_sessions DROP CONSTRAINT IF EXISTS auth_sessions_agency_name_check;
ALTER TABLE public.auth_sessions ADD CONSTRAINT auth_sessions_agency_name_check
    CHECK (agency_name_at_login IS NULL OR char_length(btrim(agency_name_at_login)) > 0);

-- No backfill of login roles: the current role is not evidence of a past role.
CREATE OR REPLACE FUNCTION public.guard_auth_session_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.id, NEW.user_id, NEW.agency_id_at_login, NEW.agency_name_at_login, NEW.role_at_login, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.agency_id_at_login, OLD.agency_name_at_login, OLD.role_at_login, OLD.created_at, OLD.expires_at)
       OR NEW.last_seen_at < OLD.last_seen_at
       OR (OLD.ended_at IS NOT NULL AND ROW(NEW.ended_at, NEW.end_reason) IS DISTINCT FROM ROW(OLD.ended_at, OLD.end_reason)) THEN
        RAISE EXCEPTION 'Session identity, expiry and revocation are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_auth_session_update() FROM PUBLIC;

-- Filled only by the later explicit operator transition, never by migration or reads.
-- Per-resource evidence survives account/agency deletion and audit retention.
CREATE TABLE IF NOT EXISTS public.supervision_agency_provenance (
    resource_kind text NOT NULL,
    resource_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    agency_id uuid NOT NULL,
    agency_name varchar(500) NOT NULL,
    operation_id uuid NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    basis text NOT NULL DEFAULT 'owner_affiliation_before_global_scope',
    CONSTRAINT supervision_agency_provenance_pkey PRIMARY KEY (resource_kind,resource_id),
    CONSTRAINT supervision_agency_provenance_kind_check CHECK (resource_kind = ANY (ARRAY['prediction'::text, 'optimization'::text, 'analysis'::text, 'bus-models'::text, 'buses'::text, 'depots'::text, 'shifts'::text, 'auxiliary-trips'::text, 'gtfs-routes'::text])),
    CONSTRAINT supervision_agency_provenance_name_check CHECK (char_length(btrim(agency_name)) > 0),
    CONSTRAINT supervision_agency_provenance_basis_check CHECK (basis = 'owner_affiliation_before_global_scope')
);
CREATE INDEX IF NOT EXISTS supervision_agency_provenance_owner_idx
    ON public.supervision_agency_provenance(owner_user_id,resource_kind,resource_id);
CREATE INDEX IF NOT EXISTS supervision_agency_provenance_operation_idx
    ON public.supervision_agency_provenance(operation_id);
CREATE OR REPLACE FUNCTION public.reject_agency_provenance_change()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    RAISE EXCEPTION 'Agency provenance is immutable' USING ERRCODE = '23514';
END;
$guard$;
REVOKE ALL ON FUNCTION public.reject_agency_provenance_change() FROM PUBLIC;
DROP TRIGGER IF EXISTS agency_provenance_immutable ON public.supervision_agency_provenance;
CREATE TRIGGER agency_provenance_immutable BEFORE UPDATE OR DELETE ON public.supervision_agency_provenance
    FOR EACH ROW EXECUTE FUNCTION public.reject_agency_provenance_change();
REVOKE ALL ON public.supervision_agency_provenance FROM PUBLIC,elettra_audit_writer,elettra_audit_maintainer;
GRANT SELECT ON public.supervision_agency_provenance TO elettra_audit_writer,elettra_audit_maintainer;
COMMIT;
