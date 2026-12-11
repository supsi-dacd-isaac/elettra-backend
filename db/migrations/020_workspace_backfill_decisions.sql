-- Operator-private, durable backfill decisions. Populated only by the offline command.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM public.workspace_schema_state
        WHERE id AND schema_version = 1 AND phase = 'expansion') THEN
        RAISE EXCEPTION 'Workspace expansion 019 is required';
    END IF;
END $$;

-- Historical identities deliberately have no cascading FK into mutable business data.
CREATE TABLE IF NOT EXISTS public.workspace_backfill_decisions (
    subject_kind text NOT NULL CHECK (subject_kind IN
        ('account','model','bus','depot','shift','prediction','optimization',
         'analysis','revision','auxiliary_trip','private_stop')),
    subject_id uuid NOT NULL,
    policy_version text NOT NULL CHECK (policy_version = 'initial-workspace-v1'),
    classification text NOT NULL CHECK (classification IN ('resolved','missing','conflicting','invalid','supervisor')),
    disposition text NOT NULL CHECK (disposition IN ('initial_workspace','mapped','preserved_unassigned','global_supervisor')),
    workspace_id uuid,
    reasons text[] NOT NULL CHECK (array_position(reasons, NULL) IS NULL),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (subject_kind, subject_id),
    CHECK ((workspace_id IS NOT NULL) = (disposition IN ('initial_workspace','mapped'))),
    CHECK ((classification = 'supervisor') = (disposition = 'global_supervisor')),
    CHECK (disposition NOT IN ('initial_workspace','global_supervisor') OR subject_kind = 'account'),
    CHECK (disposition <> 'mapped' OR subject_kind <> 'account'),
    CHECK (workspace_id IS NULL OR classification = 'resolved')
);
REVOKE ALL ON public.workspace_backfill_decisions FROM PUBLIC;

-- Catch deployment default privileges that would expose operator-only decisions.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_class c, LATERAL aclexplode(c.relacl) a
        WHERE c.oid = 'public.workspace_backfill_decisions'::regclass AND a.grantee <> c.relowner) THEN
        RAISE EXCEPTION 'Backfill decisions require owner-only privileges';
    END IF;
END $$;
COMMIT;
