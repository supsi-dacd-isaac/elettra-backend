-- Activate narrow API and mail-reader capabilities after installing migration 027.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL search_path=pg_catalog,public;
DO $prerequisites$
BEGIN
    IF to_regprocedure('public.ws_remove_empty_workspace(uuid,uuid)') IS NULL
       OR to_regclass('public.workspace_account_security') IS NULL THEN
        RAISE EXCEPTION 'Workspace removal API requires migration 027';
    END IF;
END
$prerequisites$;
CREATE OR REPLACE FUNCTION public.ws_track_account_security()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $body$
BEGIN
    IF TG_OP='INSERT' THEN
        INSERT INTO public.workspace_account_security(user_id,security_agency_id,reference_agency_id,name_scope_agency_id)
            VALUES(NEW.id,NEW.company_id,NEW.company_id,NEW.company_id);
    ELSIF NEW.company_id IS DISTINCT FROM OLD.company_id AND EXISTS (
            SELECT FROM public.workspace_account_security s
            WHERE s.user_id=NEW.id AND s.reference_agency_id IS DISTINCT FROM NEW.company_id) THEN
        -- Explicit authority edits keep their existing credential-invalidation meaning.
        UPDATE public.workspace_account_security
            SET security_agency_id=NEW.company_id,reference_agency_id=NEW.company_id
            WHERE user_id=NEW.id;
    END IF;
    RETURN NEW;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_track_account_security() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION public.ws_account_security(uuid) TO
    elettra_workspace_api,elettra_recovery_api,elettra_recovery_worker,
    elettra_verification_api,elettra_verification_worker;
GRANT EXECUTE ON FUNCTION public.ws_removal_blockers(uuid,uuid),
    public.ws_remove_empty_workspace(uuid,uuid) TO elettra_workspace_api;
COMMIT;
