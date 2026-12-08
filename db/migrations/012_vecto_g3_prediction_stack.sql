BEGIN;

ALTER TABLE public.prediction_runs
    DROP CONSTRAINT prediction_runs_prediction_stack_check,
    ADD CONSTRAINT prediction_runs_prediction_stack_check
        CHECK (prediction_stack IN ('legacy', 'vecto-g2', 'vecto-g3', 'vecto-g0-transfer'));

COMMIT;
