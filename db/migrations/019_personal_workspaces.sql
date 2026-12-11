-- Optional personal-workspace expansion; no backfill or runtime activation.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
SET LOCAL search_path=pg_catalog,public;
DO $prerequisites$
DECLARE installed integer;
BEGIN
    IF to_regclass('public.email_verification_accounts') IS NULL OR
       to_regclass('public.email_verification_requests') IS NULL OR
       to_regclass('public.email_verification_jobs') IS NULL OR
       to_regclass('public.email_verification_tokens') IS NULL THEN
        RAISE EXCEPTION 'Apply migrations through 018 before workspace storage';
    END IF;
    SELECT count(*) INTO installed FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname IN ('personal_workspaces','workspace_resource_links','personal_workspace_preferences','workspace_schema_state');
    IF installed NOT IN (0,4) THEN
        RAISE EXCEPTION 'Partial workspace storage requires operator review';
    END IF;
    IF installed=4 THEN
        IF NOT EXISTS(SELECT 1 FROM public.workspace_schema_state WHERE id AND schema_version=1 AND phase='expansion') THEN
            RAISE EXCEPTION 'Workspace expansion cannot overwrite another lifecycle state';
        END IF;
    END IF;
END;
$prerequisites$;
DO $roles$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['elettra_workspace_api','elettra_workspace_mapper'] LOOP
        IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN',role_name);
        END IF;
        IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name AND
          (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
          OR EXISTS(SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=role_name) THEN
            RAISE EXCEPTION 'Workspace groups must be unprivileged NOLOGIN roles';
        END IF;
    END LOOP;
END;
$roles$;
CREATE TABLE IF NOT EXISTS public.personal_workspaces (
	id UUID DEFAULT gen_random_uuid() NOT NULL,
	owner_user_id UUID NOT NULL,
	agency_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	CONSTRAINT personal_workspaces_pkey PRIMARY KEY (id),
	CONSTRAINT personal_workspaces_owner_fkey FOREIGN KEY(owner_user_id) REFERENCES users (id) ON DELETE CASCADE,
	CONSTRAINT personal_workspaces_agency_fkey FOREIGN KEY(agency_id) REFERENCES gtfs_agencies (id) ON DELETE RESTRICT,
	CONSTRAINT personal_workspaces_owner_agency_key UNIQUE (owner_user_id, agency_id),
	CONSTRAINT personal_workspaces_identity_key UNIQUE (id, owner_user_id),
	CONSTRAINT personal_workspaces_clock_check CHECK (isfinite(created_at))
);
CREATE INDEX IF NOT EXISTS personal_workspaces_agency_idx ON public.personal_workspaces (agency_id, owner_user_id);
CREATE TABLE IF NOT EXISTS public.workspace_resource_links (
	resource_kind TEXT NOT NULL,
	resource_id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	owner_user_id UUID NOT NULL,
	linked_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	model_id UUID,
	bus_id UUID,
	depot_id UUID,
	shift_id UUID,
	prediction_id UUID,
	optimization_id UUID,
	analysis_id UUID,
	revision_id UUID,
	auxiliary_trip_id UUID,
	private_stop_id UUID,
	CONSTRAINT workspace_resource_links_pkey PRIMARY KEY (resource_kind, resource_id),
	CONSTRAINT workspace_resource_links_workspace_fkey FOREIGN KEY(workspace_id, owner_user_id) REFERENCES public.personal_workspaces (id, owner_user_id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_model_fkey FOREIGN KEY(model_id) REFERENCES buses_models (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_bus_fkey FOREIGN KEY(bus_id) REFERENCES buses (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_depot_fkey FOREIGN KEY(depot_id) REFERENCES depots (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_shift_fkey FOREIGN KEY(shift_id) REFERENCES shifts (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_prediction_fkey FOREIGN KEY(prediction_id) REFERENCES prediction_runs (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_optimization_fkey FOREIGN KEY(optimization_id) REFERENCES optimization_runs (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_analysis_fkey FOREIGN KEY(analysis_id) REFERENCES yearly_analysis (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_revision_fkey FOREIGN KEY(revision_id) REFERENCES yearly_analysis_weather_revisions (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_auxiliary_trip_fkey FOREIGN KEY(auxiliary_trip_id) REFERENCES gtfs_trips (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_private_stop_fkey FOREIGN KEY(private_stop_id) REFERENCES gtfs_stops (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_identity_check CHECK (num_nonnulls(model_id,bus_id,depot_id,shift_id,prediction_id,optimization_id,analysis_id,revision_id,auxiliary_trip_id,private_stop_id) = 1 AND CASE resource_kind WHEN 'model' THEN model_id IS NOT NULL AND resource_id = model_id WHEN 'bus' THEN bus_id IS NOT NULL AND resource_id = bus_id WHEN 'depot' THEN depot_id IS NOT NULL AND resource_id = depot_id WHEN 'shift' THEN shift_id IS NOT NULL AND resource_id = shift_id WHEN 'prediction' THEN prediction_id IS NOT NULL AND resource_id = prediction_id WHEN 'optimization' THEN optimization_id IS NOT NULL AND resource_id = optimization_id WHEN 'analysis' THEN analysis_id IS NOT NULL AND resource_id = analysis_id WHEN 'revision' THEN revision_id IS NOT NULL AND resource_id = revision_id WHEN 'auxiliary_trip' THEN auxiliary_trip_id IS NOT NULL AND resource_id = auxiliary_trip_id WHEN 'private_stop' THEN private_stop_id IS NOT NULL AND resource_id = private_stop_id ELSE false END),
	CONSTRAINT workspace_resource_links_clock_check CHECK (isfinite(linked_at))
);
CREATE INDEX IF NOT EXISTS workspace_resource_links_analysis_idx ON public.workspace_resource_links (analysis_id) WHERE analysis_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_auxiliary_trip_idx ON public.workspace_resource_links (auxiliary_trip_id) WHERE auxiliary_trip_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_bus_idx ON public.workspace_resource_links (bus_id) WHERE bus_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_depot_idx ON public.workspace_resource_links (depot_id) WHERE depot_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_model_idx ON public.workspace_resource_links (model_id) WHERE model_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_optimization_idx ON public.workspace_resource_links (optimization_id) WHERE optimization_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_owner_idx ON public.workspace_resource_links (owner_user_id, resource_kind, resource_id);
CREATE INDEX IF NOT EXISTS workspace_resource_links_prediction_idx ON public.workspace_resource_links (prediction_id) WHERE prediction_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_private_stop_idx ON public.workspace_resource_links (private_stop_id) WHERE private_stop_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_revision_idx ON public.workspace_resource_links (revision_id) WHERE revision_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_shift_idx ON public.workspace_resource_links (shift_id) WHERE shift_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_workspace_idx ON public.workspace_resource_links (workspace_id, resource_kind, resource_id);
CREATE TABLE IF NOT EXISTS public.personal_workspace_preferences (
	user_id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	CONSTRAINT personal_workspace_preferences_pkey PRIMARY KEY (user_id),
	CONSTRAINT personal_workspace_preferences_workspace_fkey FOREIGN KEY(workspace_id, user_id) REFERENCES public.personal_workspaces (id, owner_user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS personal_workspace_preferences_workspace_idx ON public.personal_workspace_preferences (workspace_id, user_id);
CREATE TABLE IF NOT EXISTS public.workspace_schema_state (
	id BOOLEAN DEFAULT true NOT NULL,
	schema_version INTEGER DEFAULT 1 NOT NULL,
	phase TEXT DEFAULT 'expansion' NOT NULL,
	installed_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	CONSTRAINT workspace_schema_state_pkey PRIMARY KEY (id),
	CONSTRAINT workspace_schema_state_singleton_check CHECK (id),
	CONSTRAINT workspace_schema_state_version_check CHECK (schema_version = 1 AND phase = 'expansion'),
	CONSTRAINT workspace_schema_state_clock_check CHECK (isfinite(installed_at))
);
INSERT INTO public.workspace_schema_state(id) VALUES(true) ON CONFLICT(id) DO NOTHING;
CREATE OR REPLACE FUNCTION public.guard_personal_workspace() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'Workspace identity is immutable' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM public.users WHERE id=NEW.owner_user_id AND role IN ('admin','analyst','viewer')) THEN
        RAISE EXCEPTION 'Workspace requires an ordinary owner' USING ERRCODE='23514';
    END IF;
    IF NOT isfinite(NEW.created_at) OR NEW.created_at < transaction_timestamp() OR NEW.created_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Invalid workspace creation clock' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_personal_workspace() FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.guard_workspace_link() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

DECLARE original_owner uuid; recorded_agency uuid; selected_agency uuid;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'Workspace resource mapping is immutable' USING ERRCODE='23514';
    END IF;
    -- Serialize mapping transactions so deferred neighbour checks see the
    -- preceding committed mapping; no locks or writes on original business rows.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Workspace mapping requires read committed isolation' USING ERRCODE='23514';
    END IF;
    PERFORM pg_advisory_xact_lock(573916420199::bigint);
    SELECT agency_id INTO selected_agency FROM public.personal_workspaces
      WHERE id=NEW.workspace_id AND owner_user_id=NEW.owner_user_id;
    IF selected_agency IS NULL OR NOT EXISTS(SELECT 1 FROM public.users
      WHERE id=NEW.owner_user_id AND role IN ('admin','analyst','viewer')) THEN
        RAISE EXCEPTION 'Invalid workspace resource owner' USING ERRCODE='23514';
    END IF;
    CASE NEW.resource_kind
      WHEN 'model' THEN SELECT user_id INTO original_owner FROM public.buses_models WHERE id=NEW.resource_id;
      WHEN 'bus' THEN SELECT user_id INTO original_owner FROM public.buses WHERE id=NEW.resource_id;
      WHEN 'depot' THEN SELECT user_id INTO original_owner FROM public.depots WHERE id=NEW.resource_id;
      WHEN 'prediction' THEN SELECT user_id,agency_id_at_creation INTO original_owner,recorded_agency FROM public.prediction_runs WHERE id=NEW.resource_id;
      WHEN 'optimization' THEN SELECT user_id,agency_id_at_creation INTO original_owner,recorded_agency FROM public.optimization_runs WHERE id=NEW.resource_id;
      WHEN 'analysis' THEN SELECT agency_id_at_creation INTO recorded_agency FROM public.yearly_analysis WHERE id=NEW.resource_id;
      WHEN 'auxiliary_trip' THEN
        IF EXISTS(SELECT 1 FROM public.gtfs_trips WHERE id=NEW.resource_id AND status='gtfs') THEN
            RAISE EXCEPTION 'Official GTFS is not private workspace data' USING ERRCODE='23514';
        END IF;
        SELECT r.agency_id INTO recorded_agency FROM public.gtfs_trips t JOIN public.gtfs_routes r ON r.id=t.route_id WHERE t.id=NEW.resource_id;
      WHEN 'private_stop' THEN
        IF EXISTS(SELECT 1 FROM public.gtfs_stops_times s JOIN public.gtfs_trips t ON t.id=s.trip_id
          WHERE s.stop_id=NEW.resource_id AND t.status='gtfs') THEN
            RAISE EXCEPTION 'Official GTFS is not private workspace data' USING ERRCODE='23514';
        END IF;
      ELSE NULL;
    END CASE;
    IF original_owner IS NOT NULL AND original_owner <> NEW.owner_user_id THEN
        RAISE EXCEPTION 'Resource belongs to a different owner' USING ERRCODE='23514';
    END IF;
    IF recorded_agency IS NOT NULL AND recorded_agency <> selected_agency THEN
        RAISE EXCEPTION 'Resource company does not match workspace' USING ERRCODE='23514';
    END IF;
    IF NOT isfinite(NEW.linked_at) OR NEW.linked_at < transaction_timestamp() OR NEW.linked_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Invalid workspace mapping clock' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_workspace_link() FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.guard_workspace_neighbours() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    IF EXISTS(
      WITH edges AS (
        SELECT 'bus'::text kind,id id,'model'::text parent_kind,bus_model_id parent_id FROM public.buses WHERE (NEW.resource_kind='bus' AND id=NEW.resource_id) OR (NEW.resource_kind='model' AND bus_model_id=NEW.resource_id)
        UNION ALL SELECT 'shift'::text kind,id id,'bus'::text parent_kind,bus_id parent_id FROM public.shifts WHERE (NEW.resource_kind='shift' AND id=NEW.resource_id) OR (NEW.resource_kind='bus' AND bus_id=NEW.resource_id)
        UNION ALL SELECT 'prediction'::text kind,id id,'model'::text parent_kind,bus_model_id parent_id FROM public.prediction_runs WHERE (NEW.resource_kind='prediction' AND id=NEW.resource_id) OR (NEW.resource_kind='model' AND bus_model_id=NEW.resource_id)
        UNION ALL SELECT 'prediction'::text kind,id id,'shift'::text parent_kind,shift_id parent_id FROM public.prediction_runs WHERE (NEW.resource_kind='prediction' AND id=NEW.resource_id) OR (NEW.resource_kind='shift' AND shift_id=NEW.resource_id)
        UNION ALL SELECT 'prediction'::text kind,id id,'analysis'::text parent_kind,yearly_analysis_id parent_id FROM public.prediction_runs WHERE (NEW.resource_kind='prediction' AND id=NEW.resource_id) OR (NEW.resource_kind='analysis' AND yearly_analysis_id=NEW.resource_id)
        UNION ALL SELECT 'optimization'::text kind,id id,'model'::text parent_kind,bus_model_id parent_id FROM public.optimization_runs WHERE (NEW.resource_kind='optimization' AND id=NEW.resource_id) OR (NEW.resource_kind='model' AND bus_model_id=NEW.resource_id)
        UNION ALL SELECT 'analysis'::text kind,id id,'optimization'::text parent_kind,optimization_run_id parent_id FROM public.yearly_analysis WHERE (NEW.resource_kind='analysis' AND id=NEW.resource_id) OR (NEW.resource_kind='optimization' AND optimization_run_id=NEW.resource_id)
        UNION ALL SELECT 'revision'::text kind,id id,'analysis'::text parent_kind,yearly_analysis_id parent_id FROM public.yearly_analysis_weather_revisions WHERE (NEW.resource_kind='revision' AND id=NEW.resource_id) OR (NEW.resource_kind='analysis' AND yearly_analysis_id=NEW.resource_id)
        UNION ALL SELECT 'depot'::text kind,id id,'private_stop'::text parent_kind,stop_id parent_id FROM public.depots WHERE (NEW.resource_kind='depot' AND id=NEW.resource_id) OR (NEW.resource_kind='private_stop' AND stop_id=NEW.resource_id)
        UNION ALL SELECT 'shift'::text kind,shift_id id,'auxiliary_trip'::text parent_kind,trip_id parent_id FROM public.shifts_structures WHERE (NEW.resource_kind='shift' AND shift_id=NEW.resource_id) OR (NEW.resource_kind='auxiliary_trip' AND trip_id=NEW.resource_id)
        UNION ALL SELECT 'prediction'::text kind,prediction_run_id id,'auxiliary_trip'::text parent_kind,trip_id parent_id FROM public.trip_predictions WHERE (NEW.resource_kind='prediction' AND prediction_run_id=NEW.resource_id) OR (NEW.resource_kind='auxiliary_trip' AND trip_id=NEW.resource_id)
        UNION ALL SELECT 'auxiliary_trip'::text kind,trip_id id,'private_stop'::text parent_kind,stop_id parent_id FROM public.gtfs_stops_times WHERE (NEW.resource_kind='auxiliary_trip' AND trip_id=NEW.resource_id) OR (NEW.resource_kind='private_stop' AND stop_id=NEW.resource_id)
      )
      SELECT 1 FROM edges e JOIN public.workspace_resource_links c ON c.resource_kind=e.kind AND c.resource_id=e.id
        JOIN public.workspace_resource_links p ON p.resource_kind=e.parent_kind AND p.resource_id=e.parent_id
      WHERE (c.resource_kind=NEW.resource_kind AND c.resource_id=NEW.resource_id
          OR p.resource_kind=NEW.resource_kind AND p.resource_id=NEW.resource_id)
        AND c.workspace_id<>p.workspace_id
    ) THEN
        RAISE EXCEPTION 'Linked private resources require the same workspace' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_workspace_neighbours() FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.guard_workspace_preference() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    IF NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'Workspace preference owner is immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_workspace_preference() FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.guard_workspace_schema_state() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    RAISE EXCEPTION 'Workspace expansion state is immutable' USING ERRCODE='23514';
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_workspace_schema_state() FROM PUBLIC;
DROP TRIGGER IF EXISTS personal_workspaces_guard ON public.personal_workspaces;
CREATE TRIGGER personal_workspaces_guard BEFORE INSERT OR UPDATE ON public.personal_workspaces FOR EACH ROW EXECUTE FUNCTION public.guard_personal_workspace();
DROP TRIGGER IF EXISTS workspace_resource_links_guard ON public.workspace_resource_links;
CREATE TRIGGER workspace_resource_links_guard BEFORE INSERT OR UPDATE ON public.workspace_resource_links FOR EACH ROW EXECUTE FUNCTION public.guard_workspace_link();
DROP TRIGGER IF EXISTS workspace_resource_neighbours_guard ON public.workspace_resource_links;
CREATE CONSTRAINT TRIGGER workspace_resource_neighbours_guard AFTER INSERT ON public.workspace_resource_links DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_workspace_neighbours();
DROP TRIGGER IF EXISTS personal_workspace_preferences_guard ON public.personal_workspace_preferences;
CREATE TRIGGER personal_workspace_preferences_guard BEFORE UPDATE ON public.personal_workspace_preferences FOR EACH ROW EXECUTE FUNCTION public.guard_workspace_preference();
DROP TRIGGER IF EXISTS workspace_schema_state_guard ON public.workspace_schema_state;
CREATE TRIGGER workspace_schema_state_guard BEFORE UPDATE OR DELETE ON public.workspace_schema_state FOR EACH ROW EXECUTE FUNCTION public.guard_workspace_schema_state();
REVOKE ALL ON public.personal_workspaces FROM PUBLIC;
REVOKE ALL ON public.workspace_resource_links FROM PUBLIC;
REVOKE ALL ON public.personal_workspace_preferences FROM PUBLIC;
REVOKE ALL ON public.workspace_schema_state FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO elettra_workspace_api;
REVOKE ALL ON public.personal_workspaces FROM elettra_workspace_api;
REVOKE ALL ON public.workspace_resource_links FROM elettra_workspace_api;
REVOKE ALL ON public.personal_workspace_preferences FROM elettra_workspace_api;
REVOKE ALL ON public.workspace_schema_state FROM elettra_workspace_api;
GRANT SELECT ON public.personal_workspaces TO elettra_workspace_api;
GRANT INSERT (id, owner_user_id, agency_id) ON public.personal_workspaces TO elettra_workspace_api;
GRANT SELECT ON public.workspace_resource_links TO elettra_workspace_api;
GRANT SELECT ON public.personal_workspace_preferences TO elettra_workspace_api;
GRANT INSERT (user_id, workspace_id) ON public.personal_workspace_preferences TO elettra_workspace_api;
GRANT UPDATE (workspace_id) ON public.personal_workspace_preferences TO elettra_workspace_api;
GRANT SELECT ON public.workspace_schema_state TO elettra_workspace_api;
GRANT SELECT (id, role) ON public.users TO elettra_workspace_api;
GRANT SELECT (id) ON public.gtfs_agencies TO elettra_workspace_api;
GRANT USAGE ON SCHEMA public TO elettra_workspace_mapper;
REVOKE ALL ON public.personal_workspaces FROM elettra_workspace_mapper;
REVOKE ALL ON public.workspace_resource_links FROM elettra_workspace_mapper;
REVOKE ALL ON public.personal_workspace_preferences FROM elettra_workspace_mapper;
REVOKE ALL ON public.workspace_schema_state FROM elettra_workspace_mapper;
GRANT SELECT ON public.personal_workspaces TO elettra_workspace_mapper;
GRANT INSERT (id, owner_user_id, agency_id) ON public.personal_workspaces TO elettra_workspace_mapper;
GRANT SELECT ON public.workspace_resource_links TO elettra_workspace_mapper;
GRANT INSERT (workspace_id, owner_user_id, resource_kind, resource_id, model_id, bus_id, depot_id, shift_id, prediction_id, optimization_id, analysis_id, revision_id, auxiliary_trip_id, private_stop_id) ON public.workspace_resource_links TO elettra_workspace_mapper;
GRANT SELECT ON public.personal_workspace_preferences TO elettra_workspace_mapper;
GRANT SELECT ON public.workspace_schema_state TO elettra_workspace_mapper;
GRANT SELECT (id, role) ON public.users TO elettra_workspace_mapper;
GRANT SELECT (id) ON public.gtfs_agencies TO elettra_workspace_mapper;
GRANT SELECT (id, user_id) ON public.buses_models TO elettra_workspace_mapper;
GRANT SELECT (id, user_id, bus_model_id) ON public.buses TO elettra_workspace_mapper;
GRANT SELECT (id, user_id, stop_id) ON public.depots TO elettra_workspace_mapper;
GRANT SELECT (id, bus_id) ON public.shifts TO elettra_workspace_mapper;
GRANT SELECT (id, user_id, shift_id, bus_model_id, yearly_analysis_id, agency_id_at_creation) ON public.prediction_runs TO elettra_workspace_mapper;
GRANT SELECT (id, user_id, bus_model_id, agency_id_at_creation) ON public.optimization_runs TO elettra_workspace_mapper;
GRANT SELECT (id, optimization_run_id, agency_id_at_creation) ON public.yearly_analysis TO elettra_workspace_mapper;
GRANT SELECT (id, yearly_analysis_id) ON public.yearly_analysis_weather_revisions TO elettra_workspace_mapper;
GRANT SELECT (id, status, route_id) ON public.gtfs_trips TO elettra_workspace_mapper;
GRANT SELECT (id, agency_id) ON public.gtfs_routes TO elettra_workspace_mapper;
GRANT SELECT (id) ON public.gtfs_stops TO elettra_workspace_mapper;
GRANT SELECT (trip_id, stop_id) ON public.gtfs_stops_times TO elettra_workspace_mapper;
GRANT SELECT (shift_id, trip_id) ON public.shifts_structures TO elettra_workspace_mapper;
GRANT SELECT (prediction_run_id, trip_id) ON public.trip_predictions TO elettra_workspace_mapper;
COMMIT;
