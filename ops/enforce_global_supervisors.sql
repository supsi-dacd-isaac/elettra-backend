-- Owner-only final constraint, AFTER the coordinated code/account conversion.
-- This script performs no account conversion, session revocation or data deletion.
-- SAME connection: SET elettra.global_supervisors_ack = 'enforce-global-supervisors';
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $operator$
BEGIN
    IF current_setting('elettra.global_supervisors_ack', true) IS DISTINCT FROM 'enforce-global-supervisors' THEN
        RAISE EXCEPTION 'Explicit global-supervisor cutover acknowledgement is required';
    END IF;
    IF NOT (pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid='public.users'::regclass), 'MEMBER')
            AND pg_has_role(session_user, (SELECT relowner FROM pg_class WHERE oid='public.users'::regclass), 'MEMBER')) THEN
        RAISE EXCEPTION 'Global-supervisor cutover requires the migration owner';
    END IF;
    IF to_regclass('public.supervision_agency_provenance') IS NULL
       OR NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='public.auth_sessions'::regclass
                      AND attname='role_at_login' AND NOT attisdropped) THEN
        RAISE EXCEPTION 'Apply migration 016 before global-supervisor cutover';
    END IF;
END;
$operator$;
LOCK TABLE public.users IN SHARE ROW EXCLUSIVE MODE;
ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_global_supervisor_check;
ALTER TABLE public.users ADD CONSTRAINT users_global_supervisor_check
    CHECK (role <> 'supervisor' OR company_id IS NULL);
COMMIT;
