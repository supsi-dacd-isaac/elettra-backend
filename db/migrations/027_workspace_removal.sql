-- Prepare empty-workspace removal. Runtime activation and HTTP integration follow separately.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;

LOCK TABLE public.users, public.personal_workspaces IN SHARE ROW EXCLUSIVE MODE;

DO $prerequisites$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.users'::regclass
                   AND conname='users_initial_agency_fkey')
       OR to_regclass('public.workspace_history_cutover') IS NULL
       OR EXISTS(SELECT FROM pg_constraint
                 WHERE conrelid='public.elevation_profile_cleanup_jobs'::regclass AND contype='f')
       OR to_regclass('public.workspace_account_security') IS NULL AND EXISTS (
           SELECT FROM public.users u WHERE u.role <> 'supervisor' AND NOT EXISTS (
               SELECT FROM public.personal_workspaces w
               WHERE w.owner_user_id=u.id AND w.agency_id=u.company_id)) THEN
        RAISE EXCEPTION 'Workspace removal requires completed account/history transition and migration 025';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='elettra_workspace_remover') THEN
        CREATE ROLE elettra_workspace_remover NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    IF EXISTS(SELECT FROM pg_roles r WHERE r.rolname='elettra_workspace_remover'
              AND (r.rolcanlogin OR r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls
                   OR EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))) THEN
        RAISE EXCEPTION 'Unsafe workspace removal role';
    END IF;
END
$prerequisites$;

-- Private security identity survives an automatic account-reference replacement.
-- The recovery generation guard from 017 remains authoritative for credential edits.
CREATE TABLE IF NOT EXISTS public.workspace_account_security (
    user_id uuid PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    security_agency_id uuid REFERENCES public.gtfs_agencies(id) ON DELETE RESTRICT,
    reference_agency_id uuid REFERENCES public.gtfs_agencies(id) ON DELETE RESTRICT,
    name_scope_agency_id uuid REFERENCES public.gtfs_agencies(id) ON DELETE RESTRICT,
    reference_changes bigint NOT NULL DEFAULT 0 CHECK (reference_changes >= 0)
);
REVOKE ALL ON public.workspace_account_security FROM PUBLIC;
INSERT INTO public.workspace_account_security(user_id,security_agency_id,reference_agency_id,name_scope_agency_id)
    SELECT id,company_id,company_id,company_id FROM public.users ON CONFLICT(user_id) DO NOTHING;

CREATE OR REPLACE FUNCTION public.ws_track_account_security()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $body$
BEGIN
    IF TG_OP='INSERT' THEN
        INSERT INTO public.workspace_account_security(user_id,security_agency_id,reference_agency_id,name_scope_agency_id)
            VALUES(NEW.id,NEW.company_id,NEW.company_id,NEW.company_id);
    ELSIF NEW.role IS DISTINCT FROM OLD.role OR
          (NEW.company_id IS DISTINCT FROM OLD.company_id AND EXISTS (
            SELECT FROM public.workspace_account_security s
            WHERE s.user_id=NEW.id AND s.reference_agency_id IS DISTINCT FROM NEW.company_id)) THEN
        -- Explicit authority edits keep their existing credential-invalidation meaning.
        UPDATE public.workspace_account_security
            SET security_agency_id=NEW.company_id,reference_agency_id=NEW.company_id
            WHERE user_id=NEW.id;
    END IF;
    RETURN NEW;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_track_account_security() FROM PUBLIC;
DROP TRIGGER IF EXISTS users_workspace_security ON public.users;
CREATE TRIGGER users_workspace_security AFTER INSERT OR UPDATE ON public.users
    FOR EACH ROW EXECUTE FUNCTION public.ws_track_account_security();

DO $reference$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.users'::regclass
                   AND conname='users_owned_workspace_fkey') THEN
        ALTER TABLE public.users ADD CONSTRAINT users_owned_workspace_fkey
            FOREIGN KEY(id,company_id) REFERENCES public.personal_workspaces(owner_user_id,agency_id)
            DEFERRABLE INITIALLY DEFERRED;
    END IF;
END
$reference$;

-- The new runtime role receives functions only. Existing logins receive no membership.
REVOKE ALL ON public.workspace_account_security FROM elettra_workspace_remover;
GRANT USAGE ON SCHEMA public TO elettra_workspace_remover;
CREATE OR REPLACE FUNCTION public.ws_account_security(owner_id uuid)
RETURNS TABLE(security_agency_id uuid,recovery_generation bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $body$
    SELECT s.security_agency_id,u.password_recovery_generation-s.reference_changes
    FROM public.workspace_account_security s JOIN public.users u ON u.id=s.user_id
    WHERE s.user_id=owner_id AND s.reference_agency_id IS NOT DISTINCT FROM u.company_id
      AND u.password_recovery_generation >= s.reference_changes
$body$;
REVOKE ALL ON FUNCTION public.ws_account_security(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_account_security(uuid) TO elettra_workspace_remover;

-- Name uniqueness keeps its existing scope when a populated survivor becomes the account reference.
CREATE OR REPLACE FUNCTION public.ws_initial_name_scope(owner_id uuid,agency uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $body$
    SELECT EXISTS(SELECT FROM public.workspace_account_security s
                  WHERE s.user_id=owner_id AND s.name_scope_agency_id=agency)
$body$;
REVOKE ALL ON FUNCTION public.ws_initial_name_scope(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_initial_name_scope(uuid,uuid) TO elettra_workspace_api;

CREATE OR REPLACE FUNCTION public.ws_stamp()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $body$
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
        NEW.workspace_name_scope := CASE WHEN public.ws_initial_name_scope(public.ws_owner(),public.ws_agency())
            THEN NULL ELSE ws END;
    END IF;
    RETURN NEW;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_stamp() FROM PUBLIC;

-- Cleanup has deliberately no FK. Its insert/retry still serializes with removal.
CREATE OR REPLACE FUNCTION public.ws_lock_cleanup_workspace()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $body$
BEGIN
    IF NEW.personal_workspace_id IS NOT NULL AND NEW.status IN ('pending','processing') THEN
        PERFORM 1 FROM public.personal_workspaces WHERE id=NEW.personal_workspace_id FOR KEY SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Workspace not found' USING ERRCODE='23503';
        END IF;
    END IF;
    RETURN NEW;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_lock_cleanup_workspace() FROM PUBLIC;
DROP TRIGGER IF EXISTS workspace_cleanup_removal_guard ON public.elevation_profile_cleanup_jobs;
CREATE TRIGGER workspace_cleanup_removal_guard
    BEFORE INSERT OR UPDATE OF personal_workspace_id,status ON public.elevation_profile_cleanup_jobs
    FOR EACH ROW EXECUTE FUNCTION public.ws_lock_cleanup_workspace();
CREATE INDEX IF NOT EXISTS elevation_cleanup_pending_workspace_idx
    ON public.elevation_profile_cleanup_jobs(personal_workspace_id)
    WHERE status IN ('pending','processing');

CREATE OR REPLACE FUNCTION public.ws_removal_blockers(owner_id uuid,workspace uuid)
RETURNS text[] LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $body$
DECLARE blockers text[] := '{}'; relation text; has_rows boolean;
BEGIN
    IF NOT EXISTS(SELECT FROM public.personal_workspaces WHERE id=workspace AND owner_user_id=owner_id) THEN
        RAISE EXCEPTION 'Workspace not found' USING ERRCODE='P0002';
    END IF;
    IF (SELECT count(*) FROM public.personal_workspaces WHERE owner_user_id=owner_id)<2 THEN
        blockers:=array_append(blockers,'last_workspace');
    END IF;
    IF EXISTS(SELECT FROM public.workspace_resource_links WHERE workspace_id=workspace) THEN
        blockers:=array_append(blockers,'has_resources');
    ELSE
        FOREACH relation IN ARRAY ARRAY['buses_models','buses','depots','shifts','gtfs_trips','gtfs_stops',
                'prediction_runs','optimization_runs','yearly_analysis','yearly_analysis_weather_revisions'] LOOP
            EXECUTE format('SELECT EXISTS(SELECT FROM public.%I WHERE personal_workspace_id=$1)',relation)
                INTO has_rows USING workspace;
            IF has_rows THEN
                blockers:=array_append(blockers,'has_resources');
                EXIT;
            END IF;
        END LOOP;
    END IF;
    -- The accepted legacy bus exception has no link or explicit workspace stamp.
    IF NOT ('has_resources'=ANY(blockers)) AND EXISTS (
        SELECT FROM public.workspace_backfill_decisions a
        JOIN public.buses b ON b.user_id=a.subject_id AND b.personal_workspace_id IS NULL
        JOIN public.workspace_backfill_decisions d ON d.subject_kind='bus' AND d.subject_id=b.id
        JOIN public.buses_models m ON m.id=b.bus_model_id AND m.user_id<>owner_id
        WHERE a.subject_kind='account' AND a.subject_id=owner_id AND a.workspace_id=workspace
          AND a.disposition='initial_workspace' AND d.disposition='preserved_unassigned'
          AND NOT EXISTS(SELECT FROM public.workspace_resource_links l WHERE l.resource_kind='bus' AND l.resource_id=b.id)
    ) THEN
        blockers:=array_append(blockers,'has_resources');
    END IF;
    IF EXISTS(SELECT FROM public.elevation_profile_cleanup_jobs
              WHERE personal_workspace_id=workspace AND status IN ('pending','processing'))
       OR EXISTS(SELECT FROM public.prediction_runs
                 WHERE personal_workspace_id=workspace AND status IN ('pending','queued','running','processing'))
       OR EXISTS(SELECT FROM public.optimization_runs
                 WHERE personal_workspace_id=workspace AND status IN ('pending','queued','running','processing')) THEN
        blockers:=array_append(blockers,'pending_work');
    END IF;
    RETURN blockers;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_removal_blockers(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_removal_blockers(uuid,uuid) TO elettra_workspace_remover;

CREATE OR REPLACE FUNCTION public.ws_remove_empty_workspace(owner_id uuid,workspace uuid)
RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $body$
DECLARE account public.users%ROWTYPE; target public.personal_workspaces%ROWTYPE;
        replacement uuid; replacement_agency uuid; blockers text[]; security public.workspace_account_security%ROWTYPE;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Workspace removal requires read committed isolation' USING ERRCODE='25001';
    END IF;
    SELECT * INTO account FROM public.users WHERE id=owner_id FOR UPDATE;
    IF NOT FOUND OR account.role='supervisor' THEN
        RAISE EXCEPTION 'Workspace not found' USING ERRCODE='P0002';
    END IF;
    SELECT * INTO target FROM public.personal_workspaces
        WHERE id=workspace AND owner_user_id=owner_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Workspace not found' USING ERRCODE='P0002'; END IF;
    SELECT * INTO security FROM public.workspace_account_security WHERE user_id=owner_id;
    IF NOT FOUND OR security.reference_agency_id IS DISTINCT FROM account.company_id
       OR security.reference_changes > account.password_recovery_generation THEN
        RAISE EXCEPTION 'Account security context unavailable' USING ERRCODE='23514';
    END IF;
    blockers:=public.ws_removal_blockers(owner_id,workspace);
    IF cardinality(blockers)>0 THEN
        RAISE EXCEPTION 'Workspace removal blocked' USING ERRCODE='23514',DETAIL=array_to_string(blockers,',');
    END IF;
    SELECT w.id,w.agency_id INTO replacement,replacement_agency
        FROM public.personal_workspaces w JOIN public.gtfs_agencies a ON a.id=w.agency_id
        LEFT JOIN public.personal_workspace_preferences p ON p.user_id=owner_id AND p.workspace_id=w.id
        WHERE w.owner_user_id=owner_id AND w.id<>workspace
        ORDER BY (p.workspace_id IS NOT NULL) DESC,a.agency_name,w.id LIMIT 1;
    IF replacement IS NULL THEN
        RAISE EXCEPTION 'Workspace removal blocked' USING ERRCODE='23514',DETAIL='last_workspace';
    END IF;
    IF target.agency_id=account.company_id THEN
        UPDATE public.workspace_account_security SET reference_agency_id=replacement_agency,
            reference_changes=reference_changes+1 WHERE user_id=owner_id;
        UPDATE public.users SET company_id=replacement_agency WHERE id=owner_id;
    END IF;
    UPDATE public.personal_workspace_preferences SET workspace_id=replacement
        WHERE user_id=owner_id AND workspace_id=workspace;
    DELETE FROM public.personal_workspaces WHERE id=workspace AND owner_user_id=owner_id;
    RETURN replacement;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_remove_empty_workspace(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_remove_empty_workspace(uuid,uuid) TO elettra_workspace_remover;
COMMIT;
