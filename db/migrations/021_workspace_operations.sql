-- Transaction-local workspace scope. Legacy/operator connections retain their existing grants.
BEGIN;
SET LOCAL search_path=pg_catalog,public;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
CREATE OR REPLACE FUNCTION public.ws_id() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT nullif(current_setting('elettra.workspace_id',true),'')::uuid $$;
CREATE OR REPLACE FUNCTION public.ws_owner() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT nullif(current_setting('elettra.workspace_owner',true),'')::uuid $$;
CREATE OR REPLACE FUNCTION public.ws_agency() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT nullif(current_setting('elettra.workspace_agency',true),'')::uuid $$;
CREATE OR REPLACE FUNCTION public.ws_catalog_admin() RETURNS boolean LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT current_setting('elettra.catalog_admin',true)='on' $$;
CREATE OR REPLACE FUNCTION public.ws_owns(kind text, resource uuid, stored uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    SELECT CASE WHEN stored IS NOT NULL THEN stored=public.ws_id() ELSE EXISTS (
        SELECT FROM public.workspace_resource_links l WHERE l.resource_kind=kind AND l.resource_id=resource
          AND l.workspace_id=public.ws_id() AND l.owner_user_id=public.ws_owner()) END
$$;

-- Only the recorded bus is exposed. No model details or private journal entries leave this function.
CREATE OR REPLACE FUNCTION public.ws_legacy_bus(bus uuid, owner_id uuid, model uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT owner_id=public.ws_owner() AND EXISTS (
        SELECT FROM public.workspace_backfill_decisions b
        JOIN public.workspace_backfill_decisions a ON a.subject_kind='account' AND a.subject_id=owner_id
        JOIN public.buses_models m ON m.id=model AND m.user_id<>owner_id
        WHERE b.subject_kind='bus' AND b.subject_id=bus AND b.disposition='preserved_unassigned'
          AND b.classification='conflicting' AND 'owner_conflict'=ANY(b.reasons)
          AND a.disposition='initial_workspace' AND a.workspace_id=public.ws_id()
          AND NOT EXISTS(SELECT FROM public.workspace_resource_links l WHERE l.resource_kind='bus' AND l.resource_id=bus))
$$;
REVOKE ALL ON FUNCTION public.ws_legacy_bus(uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_legacy_bus(uuid,uuid,uuid) TO elettra_workspace_api;

CREATE OR REPLACE FUNCTION public.ws_common_stop(stop uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT EXISTS (SELECT FROM public.gtfs_stops_times st JOIN public.gtfs_trips t ON t.id=st.trip_id
        JOIN public.gtfs_routes r ON r.id=t.route_id WHERE st.stop_id=stop AND t.status='gtfs' AND r.agency_id=public.ws_agency())
$$;
REVOKE ALL ON FUNCTION public.ws_common_stop(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_common_stop(uuid) TO elettra_workspace_api;

CREATE OR REPLACE FUNCTION public.ws_stamp() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE ws uuid := public.ws_id();
BEGIN
    IF TG_OP='UPDATE' THEN
        IF NEW.personal_workspace_id IS DISTINCT FROM OLD.personal_workspace_id OR
           (ws IS NOT NULL AND NEW.id IS DISTINCT FROM OLD.id) THEN
            RAISE EXCEPTION 'Immutable workspace identity' USING ERRCODE='23514';
        END IF;
        IF TG_ARGV[0] IN ('model','bus') THEN
            IF NEW.workspace_name_scope IS DISTINCT FROM OLD.workspace_name_scope THEN
                RAISE EXCEPTION 'Immutable name scope' USING ERRCODE='23514';
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.personal_workspace_id IS NOT NULL AND NEW.personal_workspace_id IS DISTINCT FROM ws THEN
        RAISE EXCEPTION 'Invalid workspace identity' USING ERRCODE='23514';
    END IF;
    IF ws IS NULL THEN RETURN NEW; END IF;
    IF TG_ARGV[0]='auxiliary_trip' THEN
        IF NEW.status='gtfs' THEN RETURN NEW; END IF;
    END IF;
    NEW.personal_workspace_id := ws;
    IF TG_ARGV[0] IN ('model','bus') THEN
        NEW.workspace_name_scope := CASE WHEN EXISTS(SELECT FROM public.users u WHERE
            u.id=public.ws_owner() AND u.company_id=public.ws_agency()) THEN NULL ELSE ws END;
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.ws_stamp() FROM PUBLIC;

ALTER TABLE public.buses_models ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS buses_models_personal_workspace_idx ON public.buses_models(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.buses_models;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.buses_models
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('model');
ALTER TABLE public.buses_models ADD COLUMN IF NOT EXISTS workspace_name_scope uuid;
CREATE UNIQUE INDEX IF NOT EXISTS buses_models_personal_name_idx ON public.buses_models(user_id,name,workspace_name_scope) NULLS NOT DISTINCT;
ALTER TABLE public.buses_models DROP CONSTRAINT IF EXISTS user_buses_models_name_unique;

ALTER TABLE public.buses_models ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.buses_models;
CREATE POLICY ws_unscoped ON public.buses_models USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.buses_models;
CREATE POLICY ws_scoped ON public.buses_models TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('model', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('model', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (true));

ALTER TABLE public.buses ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS buses_personal_workspace_idx ON public.buses(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.buses;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.buses
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('bus');
ALTER TABLE public.buses ADD COLUMN IF NOT EXISTS workspace_name_scope uuid;
CREATE UNIQUE INDEX IF NOT EXISTS buses_personal_name_idx ON public.buses(user_id,name,workspace_name_scope) NULLS NOT DISTINCT;
ALTER TABLE public.buses DROP CONSTRAINT IF EXISTS bus_name_user_id_unique;

ALTER TABLE public.buses ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.buses;
CREATE POLICY ws_unscoped ON public.buses USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.buses;
CREATE POLICY ws_scoped ON public.buses TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('bus', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('bus', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (bus_model_id IS NULL OR EXISTS(SELECT FROM public.buses_models m WHERE m.id=buses.bus_model_id)));
DROP POLICY IF EXISTS ws_shared_read ON public.buses;
CREATE POLICY ws_shared_read ON public.buses FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (personal_workspace_id IS NULL AND public.ws_legacy_bus(id,user_id,bus_model_id)));

ALTER TABLE public.depots ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS depots_personal_workspace_idx ON public.depots(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.depots;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.depots
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('depot');

ALTER TABLE public.depots ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.depots;
CREATE POLICY ws_unscoped ON public.depots USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.depots;
CREATE POLICY ws_scoped ON public.depots TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('depot', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('depot', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (stop_id IS NULL OR EXISTS(SELECT FROM public.gtfs_stops s WHERE s.id=depots.stop_id)));

ALTER TABLE public.shifts ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS shifts_personal_workspace_idx ON public.shifts(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.shifts;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.shifts
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('shift');

ALTER TABLE public.shifts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.shifts;
CREATE POLICY ws_unscoped ON public.shifts USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.shifts;
CREATE POLICY ws_scoped ON public.shifts TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('shift', id, personal_workspace_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('shift', id, personal_workspace_id)) AND (bus_id IS NULL OR EXISTS(SELECT FROM public.buses b WHERE b.id=shifts.bus_id
        AND public.ws_owns('bus', b.id, b.personal_workspace_id))));

ALTER TABLE public.gtfs_trips ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS gtfs_trips_personal_workspace_idx ON public.gtfs_trips(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.gtfs_trips;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.gtfs_trips
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('auxiliary_trip');

ALTER TABLE public.gtfs_trips ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.gtfs_trips;
CREATE POLICY ws_unscoped ON public.gtfs_trips USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.gtfs_trips;
CREATE POLICY ws_scoped ON public.gtfs_trips TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (((public.ws_owns('auxiliary_trip', id, personal_workspace_id)) OR (public.ws_catalog_admin() AND status='gtfs' AND EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=gtfs_trips.route_id AND r.agency_id=public.ws_agency())))))
    WITH CHECK (public.ws_id() IS NOT NULL AND (((public.ws_owns('auxiliary_trip', id, personal_workspace_id)) OR (public.ws_catalog_admin() AND status='gtfs' AND EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=gtfs_trips.route_id AND r.agency_id=public.ws_agency())))) AND (EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=gtfs_trips.route_id AND r.agency_id=public.ws_agency())));
DROP POLICY IF EXISTS ws_shared_read ON public.gtfs_trips;
CREATE POLICY ws_shared_read ON public.gtfs_trips FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (status='gtfs' AND EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=gtfs_trips.route_id AND r.agency_id=public.ws_agency())));

ALTER TABLE public.gtfs_stops ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS gtfs_stops_personal_workspace_idx ON public.gtfs_stops(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.gtfs_stops;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.gtfs_stops
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('private_stop');

ALTER TABLE public.gtfs_stops ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.gtfs_stops;
CREATE POLICY ws_unscoped ON public.gtfs_stops USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.gtfs_stops;
CREATE POLICY ws_scoped ON public.gtfs_stops TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (((public.ws_owns('private_stop', id, personal_workspace_id)) OR (public.ws_catalog_admin() AND public.ws_common_stop(id)))))
    WITH CHECK (public.ws_id() IS NOT NULL AND (((public.ws_owns('private_stop', id, personal_workspace_id)) OR (public.ws_catalog_admin() AND public.ws_common_stop(id)))) AND (true));
DROP POLICY IF EXISTS ws_shared_read ON public.gtfs_stops;
CREATE POLICY ws_shared_read ON public.gtfs_stops FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_common_stop(id)));

ALTER TABLE public.shifts_structures ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.shifts_structures;
CREATE POLICY ws_unscoped ON public.shifts_structures USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.shifts_structures;
CREATE POLICY ws_scoped ON public.shifts_structures TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.shifts s WHERE s.id=shifts_structures.shift_id) AND EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=shifts_structures.trip_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.shifts s WHERE s.id=shifts_structures.shift_id) AND EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=shifts_structures.trip_id)) AND (true));

ALTER TABLE public.gtfs_stops_times ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.gtfs_stops_times;
CREATE POLICY ws_unscoped ON public.gtfs_stops_times USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.gtfs_stops_times;
CREATE POLICY ws_scoped ON public.gtfs_stops_times TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=gtfs_stops_times.trip_id AND (t.status<>'gtfs' OR public.ws_catalog_admin()))))
    WITH CHECK (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=gtfs_stops_times.trip_id AND (t.status<>'gtfs' OR public.ws_catalog_admin()))) AND (EXISTS(SELECT FROM public.gtfs_stops s WHERE s.id=gtfs_stops_times.stop_id)));
DROP POLICY IF EXISTS ws_shared_read ON public.gtfs_stops_times;
CREATE POLICY ws_shared_read ON public.gtfs_stops_times FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=gtfs_stops_times.trip_id)));

ALTER TABLE public.elevation_profile_jobs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.elevation_profile_jobs;
CREATE POLICY ws_unscoped ON public.elevation_profile_jobs USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.elevation_profile_jobs;
CREATE POLICY ws_scoped ON public.elevation_profile_jobs TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=elevation_profile_jobs.trip_id AND t.status<>'gtfs')))
    WITH CHECK (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=elevation_profile_jobs.trip_id AND t.status<>'gtfs')) AND (payload->>'owner_user_id'=public.ws_owner()::text));
-- Stop lookups probe by stop ID when checking official catalogue membership.
CREATE INDEX IF NOT EXISTS gtfs_stops_times_stop_trip_idx ON public.gtfs_stops_times(stop_id,trip_id);

-- FK cascades run outside row security. Inspect affected private children before the
-- parent is removed, including unresolved legacy children hidden from the caller.
CREATE OR REPLACE FUNCTION public.ws_guard_operational_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE incompatible boolean;
BEGIN
    IF public.ws_id() IS NULL THEN RETURN OLD; END IF;
    CASE TG_TABLE_NAME
      WHEN 'buses' THEN SELECT EXISTS(SELECT FROM public.shifts s WHERE s.bus_id=OLD.id
        AND NOT public.ws_owns('shift',s.id,s.personal_workspace_id)) INTO incompatible;
      WHEN 'gtfs_stops' THEN SELECT EXISTS(SELECT FROM public.depots d WHERE d.stop_id=OLD.id
        AND NOT public.ws_owns('depot',d.id,d.personal_workspace_id)) INTO incompatible;
      WHEN 'gtfs_trips' THEN SELECT EXISTS(SELECT FROM public.shifts_structures ss
        JOIN public.shifts s ON s.id=ss.shift_id WHERE ss.trip_id=OLD.id
        AND NOT public.ws_owns('shift',s.id,s.personal_workspace_id)) INTO incompatible;
    END CASE;
    IF incompatible THEN RAISE EXCEPTION 'Protected dependent record' USING ERRCODE='23503'; END IF;
    RETURN OLD;
END $$;
REVOKE ALL ON FUNCTION public.ws_guard_operational_delete() FROM PUBLIC;
DO $$ DECLARE tbl text; BEGIN
    FOREACH tbl IN ARRAY ARRAY['buses','gtfs_stops','gtfs_trips'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS personal_workspace_delete ON public.%I',tbl);
        EXECUTE format('CREATE TRIGGER personal_workspace_delete BEFORE DELETE ON public.%I
            FOR EACH ROW EXECUTE FUNCTION public.ws_guard_operational_delete()',tbl);
    END LOOP;
END $$;
COMMIT;
