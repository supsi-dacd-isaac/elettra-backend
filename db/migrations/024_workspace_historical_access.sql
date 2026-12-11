-- Freeze the readers of single-company business records before enabling scoped writes.
-- The graph journal records reference consistency. Ownership of a saved result is a
-- separate fact: a reader of the result does not acquire its referenced objects.
BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(573916420199::bigint);

DO $cutover$
DECLARE
    item record;
    stamped boolean;
    recovered bigint;
BEGIN
    IF to_regclass('public.workspace_history_cutover') IS NOT NULL THEN RETURN; END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.users'::regclass
                   AND conname='users_initial_agency_fkey') THEN
        RAISE EXCEPTION 'Historical workspace cutover requires migration 023';
    END IF;
    LOCK TABLE public.users, public.personal_workspaces, public.workspace_resource_links,
        public.workspace_backfill_decisions, public.buses_models, public.buses, public.depots,
        public.shifts, public.shifts_structures, public.gtfs_trips, public.gtfs_routes,
        public.gtfs_stops, public.gtfs_stops_times, public.elevation_profile_jobs,
        public.prediction_runs, public.trip_predictions, public.optimization_runs,
        public.yearly_analysis, public.yearly_analysis_weather_revisions IN SHARE ROW EXCLUSIVE MODE;

    CREATE TEMP TABLE history_tables(kind text PRIMARY KEY, relation regclass NOT NULL) ON COMMIT DROP;
    INSERT INTO history_tables VALUES ('model','public.buses_models'),('bus','public.buses'),
        ('depot','public.depots'),('shift','public.shifts'),('prediction','public.prediction_runs'),
        ('optimization','public.optimization_runs'),('analysis','public.yearly_analysis'),
        ('revision','public.yearly_analysis_weather_revisions'),('auxiliary_trip','public.gtfs_trips'),
        ('private_stop','public.gtfs_stops');
    FOR item IN SELECT * FROM history_tables LOOP
        EXECUTE format('SELECT EXISTS (SELECT FROM %s WHERE personal_workspace_id IS NOT NULL)',item.relation) INTO stamped;
        IF stamped THEN RAISE EXCEPTION 'Historical cutover requires a pre-workspace snapshot'; END IF;
    END LOOP;

    CREATE TEMP TABLE history_accounts ON COMMIT DROP AS
        SELECT u.id AS owner_id,u.company_id AS agency,w.id AS workspace
        FROM public.users u JOIN public.personal_workspaces w
        ON w.owner_user_id=u.id AND w.agency_id=u.company_id WHERE u.role<>'supervisor';
    CREATE UNIQUE INDEX ON history_accounts(owner_id);
    IF (SELECT count(*) FROM history_accounts)<>(SELECT count(*) FROM public.users WHERE role<>'supervisor')
       OR EXISTS (SELECT FROM public.personal_workspaces w WHERE NOT EXISTS
                 (SELECT FROM history_accounts a WHERE a.workspace=w.id)) THEN
        RAISE EXCEPTION 'Expected one original workspace per ordinary account';
    END IF;

    -- A duplicate reader is an error, never silently resolved by choosing an account.
    CREATE TEMP TABLE history_readers (
        kind text NOT NULL, id uuid NOT NULL, owner_id uuid NOT NULL,
        PRIMARY KEY(kind,id)
    ) ON COMMIT DROP;

    INSERT INTO history_readers
        SELECT 'model',m.id,a.owner_id FROM public.buses_models m JOIN history_accounts a ON a.owner_id=m.user_id
        UNION ALL SELECT 'bus',b.id,a.owner_id FROM public.buses b JOIN history_accounts a ON a.owner_id=b.user_id
        UNION ALL SELECT 'depot',d.id,a.owner_id FROM public.depots d JOIN history_accounts a ON a.owner_id=d.user_id
        UNION ALL SELECT 'optimization',o.id,a.owner_id FROM public.optimization_runs o JOIN history_accounts a ON a.owner_id=o.user_id;

    -- Match gtfs_trip_accessible_filter: a job or a bus on a referencing shift
    -- establishes ownership only when no job or shift names a different owner.
    WITH evidence AS (
        SELECT j.trip_id, j.payload->>'owner_user_id' AS owner
        FROM public.elevation_profile_jobs j WHERE j.payload->>'owner_user_id' IS NOT NULL
        UNION ALL
        SELECT ss.trip_id,b.user_id::text FROM public.shifts_structures ss
        JOIN public.shifts s ON s.id=ss.shift_id JOIN public.buses b ON b.id=s.bus_id
        WHERE b.user_id IS NOT NULL
    ), unique_reader AS (
        SELECT trip_id,min(owner) AS owner FROM evidence GROUP BY trip_id HAVING min(owner)=max(owner)
    )
    INSERT INTO history_readers SELECT 'auxiliary_trip',t.id,a.owner_id
        FROM unique_reader e JOIN history_accounts a ON a.owner_id::text=e.owner
        JOIN public.gtfs_trips t ON t.id=e.trip_id WHERE t.status<>'gtfs';

    -- Public stops retain their catalogue visibility. Only private depot stops
    -- with a unique legacy reader are eligible for an individual workspace.
    WITH unique_depot AS (
        SELECT d.stop_id,min(d.user_id::text) AS owner FROM public.depots d
        WHERE d.stop_id IS NOT NULL AND d.user_id IS NOT NULL GROUP BY d.stop_id
        HAVING count(DISTINCT d.user_id)=1
    )
    INSERT INTO history_readers SELECT 'private_stop',s.id,a.owner_id
        FROM unique_depot d JOIN history_accounts a ON a.owner_id::text=d.owner
        JOIN public.gtfs_stops s ON s.id=d.stop_id
        WHERE NOT EXISTS (SELECT FROM public.gtfs_stops_times st JOIN public.gtfs_trips t ON t.id=st.trip_id
                          WHERE st.stop_id=s.id AND t.status='gtfs');

    INSERT INTO history_readers SELECT 'shift',s.id,a.owner_id
        FROM public.shifts s JOIN public.buses b ON b.id=s.bus_id JOIN history_accounts a ON a.owner_id=b.user_id
        WHERE NOT EXISTS (
            SELECT FROM public.shifts_structures ss JOIN public.gtfs_trips t ON t.id=ss.trip_id
            WHERE ss.shift_id=s.id AND NOT (
                (t.status='gtfs' AND EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=t.route_id AND r.agency_id=a.agency))
                OR EXISTS (SELECT FROM history_readers h WHERE h.kind='auxiliary_trip' AND h.id=t.id AND h.owner_id=a.owner_id)
            )
        );

    -- Prediction detail historically checks the run, its model and the bus of
    -- its shift. An unrelated run that also used the shift is not an owner.
    INSERT INTO history_readers SELECT 'prediction',p.id,a.owner_id
        FROM public.prediction_runs p JOIN history_accounts a ON a.owner_id=p.user_id
        JOIN public.buses_models m ON m.id=p.bus_model_id AND m.user_id=p.user_id
        JOIN public.shifts s ON s.id=p.shift_id JOIN public.buses b ON b.id=s.bus_id AND b.user_id=p.user_id;

    -- yearly_analysis_owned_filter: positive evidence from the marker, the
    -- optimization or a readable prediction, and no contradictory evidence.
    INSERT INTO history_readers SELECT 'analysis',y.id,a.owner_id
        FROM public.yearly_analysis y CROSS JOIN history_accounts a
        LEFT JOIN public.optimization_runs o ON o.id=y.optimization_run_id
        WHERE (y.features->>'_owner_user_id'=a.owner_id::text OR o.user_id=a.owner_id OR EXISTS (
                   SELECT FROM public.prediction_runs p JOIN history_readers h ON h.kind='prediction' AND h.id=p.id
                   WHERE p.yearly_analysis_id=y.id AND h.owner_id=a.owner_id))
          AND (y.features->>'_owner_user_id' IS NULL OR y.features->>'_owner_user_id'=a.owner_id::text)
          AND (o.user_id IS NULL OR o.user_id=a.owner_id)
          AND NOT EXISTS (SELECT FROM public.prediction_runs p WHERE p.yearly_analysis_id=y.id
              AND (p.user_id<>a.owner_id OR NOT EXISTS (SELECT FROM public.buses_models m WHERE m.id=p.bus_model_id AND m.user_id=a.owner_id)
                   OR NOT EXISTS (SELECT FROM public.shifts s JOIN public.buses b ON b.id=s.bus_id WHERE s.id=p.shift_id AND b.user_id=a.owner_id)));
    INSERT INTO history_readers SELECT 'revision',r.id,h.owner_id
        FROM public.yearly_analysis_weather_revisions r JOIN history_readers h ON h.kind='analysis' AND h.id=r.yearly_analysis_id;

    IF EXISTS (SELECT FROM public.workspace_resource_links l JOIN history_accounts a ON a.workspace=l.workspace_id
               WHERE NOT EXISTS (SELECT FROM history_readers h WHERE h.kind=l.resource_kind
                                AND h.id=l.resource_id AND h.owner_id=a.owner_id)) THEN
        RAISE EXCEPTION 'An existing workspace link disagrees with pre-cutover access';
    END IF;

    -- These buses were readable through their owner, but cannot introduce a
    -- foreign model into new work. Keep them on the existing SELECT-only path.
    CREATE TEMP TABLE history_readonly_buses ON COMMIT DROP AS
        SELECT b.id FROM public.buses b JOIN public.buses_models m ON m.id=b.bus_model_id
        JOIN history_readers h ON h.kind='bus' AND h.id=b.id WHERE m.user_id<>b.user_id;
    IF EXISTS (SELECT FROM history_readonly_buses b WHERE NOT EXISTS (
        SELECT FROM public.workspace_backfill_decisions j
        JOIN history_readers h ON h.id=b.id AND h.kind='bus'
        JOIN public.workspace_backfill_decisions a ON a.subject_id=h.owner_id AND a.subject_kind='account'
        JOIN history_accounts ha ON ha.workspace=a.workspace_id AND ha.owner_id=h.owner_id
        WHERE j.subject_kind='bus' AND j.subject_id=b.id AND j.disposition='preserved_unassigned'
          AND a.disposition='initial_workspace')) THEN
        RAISE EXCEPTION 'Incomplete historical bus assessment; repeat the quiesced backfill';
    END IF;

    CREATE TABLE public.workspace_history_cutover (
        resource_kind text PRIMARY KEY, legacy_readable bigint NOT NULL, restored bigint NOT NULL
    );
    REVOKE ALL ON public.workspace_history_cutover FROM PUBLIC;
    FOR item IN SELECT * FROM history_tables ORDER BY kind LOOP
        -- Stamp only the missing attribution. Keep IDs, inputs, results, dates,
        -- frozen company snapshots and the original graph assessment intact.
        EXECUTE format('ALTER TABLE %s DISABLE TRIGGER personal_workspace_stamp',item.relation);
        EXECUTE format('UPDATE %s t SET personal_workspace_id=a.workspace
                FROM pg_temp.history_readers h JOIN pg_temp.history_accounts a ON a.owner_id=h.owner_id
                WHERE h.kind=$1 AND h.id=t.id
                  AND NOT (h.kind=''bus'' AND EXISTS (SELECT FROM pg_temp.history_readonly_buses b WHERE b.id=t.id))
                  AND NOT EXISTS
                (SELECT FROM public.workspace_resource_links l WHERE l.resource_kind=h.kind AND l.resource_id=h.id)',item.relation)
            USING item.kind;
        GET DIAGNOSTICS recovered = ROW_COUNT;
        EXECUTE format('ALTER TABLE %s ENABLE TRIGGER personal_workspace_stamp',item.relation);
        INSERT INTO public.workspace_history_cutover SELECT item.kind,count(*),recovered
            FROM history_readers WHERE kind=item.kind;
    END LOOP;
END;
$cutover$;

-- An otherwise malformed historical row can still be the owner's bus. The
-- frozen journal, original workspace and actual foreign model must all agree.
CREATE OR REPLACE FUNCTION public.ws_legacy_bus(bus uuid, owner_id uuid, model uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT owner_id=public.ws_owner() AND EXISTS (
        SELECT FROM public.workspace_backfill_decisions b
        JOIN public.workspace_backfill_decisions a ON a.subject_kind='account' AND a.subject_id=owner_id
        JOIN public.buses_models m ON m.id=model AND m.user_id<>owner_id
        WHERE b.subject_kind='bus' AND b.subject_id=bus AND b.disposition='preserved_unassigned'
          AND a.disposition='initial_workspace' AND a.workspace_id=public.ws_id()
          AND NOT EXISTS(SELECT FROM public.workspace_resource_links l WHERE l.resource_kind='bus' AND l.resource_id=bus))
$$;

-- A stored trip result belongs to its prediction. The original read endpoint
-- returned it even if the schedule trip was no longer accessible. The existing
-- write policy still validates both references; this grants no access to a trip.
DROP POLICY IF EXISTS ws_shared_read ON public.trip_predictions;
CREATE POLICY ws_shared_read ON public.trip_predictions FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND EXISTS
           (SELECT FROM public.prediction_runs p WHERE p.id=trip_predictions.prediction_run_id));
COMMIT;
