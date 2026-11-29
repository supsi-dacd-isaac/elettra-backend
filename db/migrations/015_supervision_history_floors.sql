-- Durable coverage floors survive retention changes and database restores.
BEGIN;
ALTER TABLE public.supervision_state ADD COLUMN IF NOT EXISTS activity_history_from timestamptz;
ALTER TABLE public.supervision_state ADD COLUMN IF NOT EXISTS security_history_from timestamptz;
ALTER TABLE public.supervision_state ADD COLUMN IF NOT EXISTS sessions_history_from timestamptz;
CREATE OR REPLACE FUNCTION public.guard_supervision_state_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.id, NEW.schema_version, NEW.installed_at) IS DISTINCT FROM ROW(OLD.id, OLD.schema_version, OLD.installed_at)
       OR (OLD.activated_at IS NOT NULL AND NEW.activated_at IS DISTINCT FROM OLD.activated_at) THEN
        RAISE EXCEPTION 'Supervision installation and activation history are immutable' USING ERRCODE = '23514';
    END IF;
    IF (OLD.activity_history_from IS NOT NULL AND (NEW.activity_history_from IS NULL OR NEW.activity_history_from < OLD.activity_history_from))
       OR (OLD.security_history_from IS NOT NULL AND (NEW.security_history_from IS NULL OR NEW.security_history_from < OLD.security_history_from))
       OR (OLD.sessions_history_from IS NOT NULL AND (NEW.sessions_history_from IS NULL OR NEW.sessions_history_from < OLD.sessions_history_from)) THEN
        RAISE EXCEPTION 'Supervision coverage floors cannot move backwards' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_supervision_state_update() FROM PUBLIC;
GRANT UPDATE (activity_history_from,security_history_from,sessions_history_from)
    ON public.supervision_state TO elettra_audit_maintainer;
COMMIT;
