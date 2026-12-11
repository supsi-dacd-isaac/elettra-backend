-- Coordinated account cutover. Run as schema owner with writers paused.
BEGIN;
SET LOCAL search_path=pg_catalog,public;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
LOCK TABLE public.users, public.email_verification_accounts, public.personal_workspaces
    IN SHARE ROW EXCLUSIVE MODE;
DO $transition$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.users'::regclass
                   AND conname='users_initial_agency_fkey') THEN
        IF EXISTS (SELECT FROM public.users u WHERE u.role <> 'supervisor' AND NOT EXISTS
                   (SELECT FROM public.personal_workspaces w WHERE w.owner_user_id=u.id AND w.agency_id=u.company_id)) THEN
            RAISE EXCEPTION 'Initial workspaces missing. Complete and verify workspace backfill before cutover.';
        END IF;
        IF EXISTS (SELECT FROM public.users u JOIN public.email_verification_accounts e ON e.user_id=u.id
                   WHERE e.email IS DISTINCT FROM u.email) THEN
            RAISE EXCEPTION 'Unresolved account email evidence. Review before cutover.';
        END IF;
        -- Classify only the snapshot at the first cutover, including accounts created
        -- by the previous release after migration 018. No verification time is inferred.
        ALTER TABLE public.email_verification_accounts DISABLE TRIGGER email_verification_accounts_guard;
        INSERT INTO public.email_verification_accounts(user_id,email,state)
            SELECT u.id,u.email,'legacy_active' FROM public.users u
            WHERE NOT EXISTS (SELECT FROM public.email_verification_accounts e WHERE e.user_id=u.id);
        ALTER TABLE public.email_verification_accounts ENABLE TRIGGER email_verification_accounts_guard;
        ALTER TABLE public.users DROP CONSTRAINT users_gtfs_agencies_id_fkey;
        ALTER TABLE public.users ADD CONSTRAINT users_initial_agency_fkey FOREIGN KEY(company_id)
            REFERENCES public.gtfs_agencies(id) ON DELETE RESTRICT;
    END IF;
END;
$transition$;
COMMIT;
