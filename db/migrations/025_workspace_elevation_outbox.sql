-- The elevation worker checks that the durable cleanup queue has no foreign keys.
-- Keep the stamped workspace UUID for scoped reads after its source has been deleted.
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE public.elevation_profile_cleanup_jobs
    DROP CONSTRAINT IF EXISTS elevation_profile_cleanup_jobs_personal_workspace_id_fkey;
COMMIT;
