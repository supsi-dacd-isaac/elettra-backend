-- Durable correlation for request batches and independent workers. No backfill.
BEGIN;
ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS audit_operation_id uuid;
ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS audit_operation_id uuid;
CREATE INDEX IF NOT EXISTS prediction_runs_audit_operation_idx ON public.prediction_runs(audit_operation_id);
CREATE INDEX IF NOT EXISTS optimization_runs_audit_operation_idx ON public.optimization_runs(audit_operation_id);

CREATE OR REPLACE FUNCTION public.guard_run_audit_operation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.audit_operation_id IS DISTINCT FROM OLD.audit_operation_id THEN
        RAISE EXCEPTION 'Simulation audit operation is immutable, including legacy unknown context' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS prediction_runs_audit_operation_guard ON public.prediction_runs;
CREATE TRIGGER prediction_runs_audit_operation_guard BEFORE UPDATE ON public.prediction_runs
FOR EACH ROW EXECUTE FUNCTION public.guard_run_audit_operation();
DROP TRIGGER IF EXISTS optimization_runs_audit_operation_guard ON public.optimization_runs;
CREATE TRIGGER optimization_runs_audit_operation_guard BEFORE UPDATE ON public.optimization_runs
FOR EACH ROW EXECUTE FUNCTION public.guard_run_audit_operation();
COMMIT;
