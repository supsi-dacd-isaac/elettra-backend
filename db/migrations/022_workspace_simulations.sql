-- Bind accepted jobs, results and their dependencies to the submitting workspace.
BEGIN;
SET LOCAL search_path=pg_catalog,public;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';

ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS prediction_runs_personal_workspace_idx ON public.prediction_runs(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.prediction_runs;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.prediction_runs
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('prediction');

ALTER TABLE public.prediction_runs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.prediction_runs;
CREATE POLICY ws_unscoped ON public.prediction_runs USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.prediction_runs;
CREATE POLICY ws_scoped ON public.prediction_runs TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('prediction', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('prediction', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (true));

ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS optimization_runs_personal_workspace_idx ON public.optimization_runs(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.optimization_runs;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.optimization_runs
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('optimization');

ALTER TABLE public.optimization_runs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.optimization_runs;
CREATE POLICY ws_unscoped ON public.optimization_runs USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.optimization_runs;
CREATE POLICY ws_scoped ON public.optimization_runs TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('optimization', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('optimization', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (true));

ALTER TABLE public.yearly_analysis ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS yearly_analysis_personal_workspace_idx ON public.yearly_analysis(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.yearly_analysis;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.yearly_analysis
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('analysis');

ALTER TABLE public.yearly_analysis ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.yearly_analysis;
CREATE POLICY ws_unscoped ON public.yearly_analysis USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.yearly_analysis;
CREATE POLICY ws_scoped ON public.yearly_analysis TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('analysis', id, personal_workspace_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('analysis', id, personal_workspace_id)) AND (true));

ALTER TABLE public.yearly_analysis_weather_revisions ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS yearly_analysis_weather_revisions_personal_workspace_idx ON public.yearly_analysis_weather_revisions(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.yearly_analysis_weather_revisions;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.yearly_analysis_weather_revisions
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('revision');

ALTER TABLE public.yearly_analysis_weather_revisions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.yearly_analysis_weather_revisions;
CREATE POLICY ws_unscoped ON public.yearly_analysis_weather_revisions USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.yearly_analysis_weather_revisions;
CREATE POLICY ws_scoped ON public.yearly_analysis_weather_revisions TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('revision', id, personal_workspace_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('revision', id, personal_workspace_id)) AND (true));

ALTER TABLE public.elevation_profile_cleanup_jobs ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS elevation_profile_cleanup_jobs_personal_workspace_idx ON public.elevation_profile_cleanup_jobs(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.elevation_profile_cleanup_jobs;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.elevation_profile_cleanup_jobs
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('cleanup');

ALTER TABLE public.elevation_profile_cleanup_jobs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.elevation_profile_cleanup_jobs;
CREATE POLICY ws_unscoped ON public.elevation_profile_cleanup_jobs USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.elevation_profile_cleanup_jobs;
CREATE POLICY ws_scoped ON public.elevation_profile_cleanup_jobs TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('cleanup', id, personal_workspace_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('cleanup', id, personal_workspace_id)) AND (true));

ALTER TABLE public.trip_predictions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.trip_predictions;
CREATE POLICY ws_unscoped ON public.trip_predictions USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.trip_predictions;
CREATE POLICY ws_scoped ON public.trip_predictions TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS (SELECT FROM public.prediction_runs p WHERE p.id=trip_predictions.prediction_run_id) AND EXISTS (SELECT FROM public.gtfs_trips t WHERE t.id=trip_predictions.trip_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (EXISTS (SELECT FROM public.prediction_runs p WHERE p.id=trip_predictions.prediction_run_id) AND EXISTS (SELECT FROM public.gtfs_trips t WHERE t.id=trip_predictions.trip_id)) AND (true));

-- These functions execute as the caller: a reference is valid only when its
-- target is readable in the already bound workspace. No private payload is returned.
CREATE OR REPLACE FUNCTION public.ws_require_reference(kind text, target uuid) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE visible boolean;
BEGIN
    IF target IS NULL THEN RETURN; END IF;
    CASE kind
      WHEN 'model' THEN SELECT EXISTS(SELECT FROM public.buses_models WHERE id=target) INTO visible;
      WHEN 'shift' THEN SELECT EXISTS(SELECT FROM public.shifts WHERE id=target) INTO visible;
      WHEN 'stop' THEN SELECT EXISTS(SELECT FROM public.gtfs_stops WHERE id=target) INTO visible;
      WHEN 'trip' THEN SELECT EXISTS(SELECT FROM public.gtfs_trips WHERE id=target) INTO visible;
      WHEN 'prediction' THEN SELECT EXISTS(SELECT FROM public.prediction_runs WHERE id=target) INTO visible;
      WHEN 'optimization' THEN SELECT EXISTS(SELECT FROM public.optimization_runs WHERE id=target) INTO visible;
      WHEN 'analysis' THEN SELECT EXISTS(SELECT FROM public.yearly_analysis WHERE id=target) INTO visible;
    END CASE;
    IF NOT visible THEN RAISE EXCEPTION 'Unavailable workspace reference' USING ERRCODE='23514'; END IF;
END $$;

CREATE OR REPLACE FUNCTION public.ws_require_list(kind text, refs jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE item text;
BEGIN
    IF refs IS NULL OR refs='null' THEN RETURN; END IF;
    IF jsonb_typeof(refs)<>'array' THEN RAISE EXCEPTION 'Invalid workspace references' USING ERRCODE='23514'; END IF;
    FOR item IN SELECT DISTINCT value FROM jsonb_array_elements_text(refs) LOOP
        PERFORM public.ws_require_reference(kind,item::uuid);
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION public.ws_guard_simulation_inputs() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE params jsonb; entry record; station jsonb;
BEGIN
    IF public.ws_id() IS NULL THEN RETURN NEW; END IF;
    IF TG_TABLE_NAME IN ('prediction_runs','optimization_runs','yearly_analysis') THEN
        IF NEW.agency_id_at_creation IS NOT NULL AND NEW.agency_id_at_creation<>public.ws_agency() THEN
            RAISE EXCEPTION 'Invalid workspace agency' USING ERRCODE='23514';
        END IF;
    END IF;
    CASE TG_TABLE_NAME
      WHEN 'prediction_runs' THEN
        PERFORM public.ws_require_reference('shift',NEW.shift_id);
        PERFORM public.ws_require_reference('model',NEW.bus_model_id);
        PERFORM public.ws_require_reference('analysis',NEW.yearly_analysis_id);
      WHEN 'optimization_runs' THEN
        params := NEW.input_params;
        PERFORM public.ws_require_reference('model',NEW.bus_model_id);
        PERFORM public.ws_require_reference('model',(params->>'bus_model_id')::uuid);
        PERFORM public.ws_require_list('shift',params->'shift_ids');
        PERFORM public.ws_require_list('prediction',NEW.prediction_run_ids);
        PERFORM public.ws_require_list('prediction',params->'prediction_run_ids');
        FOR entry IN SELECT * FROM jsonb_each_text(nullif(params->'reference_prediction_run_ids','null')) LOOP
            PERFORM public.ws_require_reference('shift',entry.key::uuid);
            PERFORM public.ws_require_reference('prediction',entry.value::uuid);
        END LOOP;
        FOR entry IN SELECT * FROM jsonb_each_text(nullif(params->'basis_run_ids','null')) LOOP
            IF entry.value::uuid<>NEW.id THEN PERFORM public.ws_require_reference('optimization',entry.value::uuid); END IF;
        END LOOP;
        PERFORM public.ws_require_reference('optimization',(params->>'basis_source_run_id')::uuid);
        FOR station IN SELECT value FROM jsonb_array_elements(nullif(params->'charging_stations','null')) LOOP
            PERFORM public.ws_require_reference('stop',(station->>'stop_id')::uuid);
        END LOOP;
      WHEN 'yearly_analysis' THEN
        IF (NEW.features->>'_owner_user_id')::uuid IS DISTINCT FROM public.ws_owner() AND
           (NEW.personal_workspace_id IS NOT NULL OR NEW.features ? '_owner_user_id') THEN
            RAISE EXCEPTION 'Invalid analysis owner' USING ERRCODE='23514';
        END IF;
        PERFORM public.ws_require_reference('optimization',NEW.optimization_run_id);
        PERFORM public.ws_require_reference('model',(NEW.features#>>'{config,bus_model_id}')::uuid);
        PERFORM public.ws_require_list('shift',NEW.features#>'{config,shift_ids}');
      WHEN 'yearly_analysis_weather_revisions' THEN
        PERFORM public.ws_require_reference('analysis',NEW.yearly_analysis_id);
        PERFORM public.ws_require_list('prediction',NEW.previous_prediction_run_ids);
        PERFORM public.ws_require_list('prediction',NEW.new_prediction_run_ids);
      WHEN 'elevation_profile_cleanup_jobs' THEN
        PERFORM public.ws_require_reference('trip',NEW.trip_id);
    END CASE;
    RETURN NEW;
EXCEPTION WHEN invalid_text_representation OR invalid_parameter_value THEN
    RAISE EXCEPTION 'Invalid workspace reference' USING ERRCODE='23514';
END $$;
REVOKE ALL ON FUNCTION public.ws_guard_simulation_inputs() FROM PUBLIC;
DROP TRIGGER IF EXISTS workspace_input_references ON public.prediction_runs;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF shift_id,bus_model_id,yearly_analysis_id,agency_id_at_creation ON public.prediction_runs
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();
DROP TRIGGER IF EXISTS workspace_input_references ON public.optimization_runs;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF bus_model_id,input_params,prediction_run_ids,agency_id_at_creation ON public.optimization_runs
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();
DROP TRIGGER IF EXISTS workspace_input_references ON public.yearly_analysis;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF optimization_run_id,features,agency_id_at_creation ON public.yearly_analysis
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();
DROP TRIGGER IF EXISTS workspace_input_references ON public.yearly_analysis_weather_revisions;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF yearly_analysis_id,previous_prediction_run_ids,new_prediction_run_ids ON public.yearly_analysis_weather_revisions
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();
DROP TRIGGER IF EXISTS workspace_input_references ON public.elevation_profile_cleanup_jobs;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF trip_id ON public.elevation_profile_cleanup_jobs
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();

-- PostgreSQL referential actions bypass RLS. Prevent a scoped delete from
-- cascading into an unassigned historical result or detaching its analysis.
CREATE OR REPLACE FUNCTION public.ws_guard_simulation_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE incompatible boolean;
BEGIN
    IF public.ws_id() IS NULL THEN RETURN OLD; END IF;
    CASE TG_TABLE_NAME
      WHEN 'shifts' THEN SELECT EXISTS(SELECT FROM public.prediction_runs p WHERE p.shift_id=OLD.id
        AND NOT public.ws_owns('prediction',p.id,p.personal_workspace_id)) INTO incompatible;
      WHEN 'gtfs_trips' THEN SELECT EXISTS(SELECT FROM public.trip_predictions tp JOIN public.prediction_runs p
        ON p.id=tp.prediction_run_id WHERE tp.trip_id=OLD.id AND NOT public.ws_owns('prediction',p.id,p.personal_workspace_id)) INTO incompatible;
      WHEN 'optimization_runs' THEN SELECT EXISTS(SELECT FROM public.yearly_analysis a WHERE a.optimization_run_id=OLD.id
        AND NOT public.ws_owns('analysis',a.id,a.personal_workspace_id)) INTO incompatible;
      WHEN 'yearly_analysis' THEN SELECT EXISTS(SELECT FROM public.prediction_runs p WHERE p.yearly_analysis_id=OLD.id
        AND NOT public.ws_owns('prediction',p.id,p.personal_workspace_id)) OR EXISTS(SELECT FROM public.yearly_analysis_weather_revisions r
        WHERE r.yearly_analysis_id=OLD.id AND NOT public.ws_owns('revision',r.id,r.personal_workspace_id)) INTO incompatible;
    END CASE;
    IF incompatible THEN RAISE EXCEPTION 'Protected dependent record' USING ERRCODE='23503'; END IF;
    RETURN OLD;
END $$;
REVOKE ALL ON FUNCTION public.ws_guard_simulation_delete() FROM PUBLIC;
DO $$ DECLARE tbl text; BEGIN
    FOREACH tbl IN ARRAY ARRAY['shifts','gtfs_trips','optimization_runs','yearly_analysis'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS workspace_simulation_dependants ON public.%I',tbl);
        EXECUTE format('CREATE TRIGGER workspace_simulation_dependants BEFORE DELETE ON public.%I FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_delete()',tbl);
    END LOOP;
END $$;
COMMIT;
