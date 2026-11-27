-- Database foundations only: no role assignment, activation, session or event backfill.
-- Run as the migration owner with CREATEROLE, never as the application writer.
BEGIN;

DO $roles$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'elettra_audit_writer') THEN
        CREATE ROLE elettra_audit_writer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'elettra_audit_maintainer') THEN
        CREATE ROLE elettra_audit_maintainer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname IN ('elettra_audit_writer', 'elettra_audit_maintainer')
          AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'Audit group roles must be unprivileged NOLOGIN roles';
    END IF;
END;
$roles$;

ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_role_check;
ALTER TABLE public.users ADD CONSTRAINT users_role_check
    CHECK (role = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text, 'supervisor'::text]));

CREATE TABLE IF NOT EXISTS public.supervision_state (
    id boolean NOT NULL DEFAULT true,
    schema_version integer NOT NULL DEFAULT 1,
    installed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    activated_at timestamptz,
    CONSTRAINT supervision_state_pkey PRIMARY KEY (id),
    CONSTRAINT supervision_state_singleton_check CHECK (id),
    CONSTRAINT supervision_state_version_check CHECK (schema_version = 1),
    CONSTRAINT supervision_state_activation_check CHECK (activated_at IS NULL OR activated_at >= installed_at)
);
INSERT INTO public.supervision_state (id) VALUES (true) ON CONFLICT (id) DO NOTHING;

-- Snapshot IDs deliberately have no foreign keys: deleted accounts/agencies
-- must not erase the session history. Authentication still checks the live user.
CREATE TABLE IF NOT EXISTS public.auth_sessions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL,
    agency_id_at_login uuid NOT NULL,
    agency_name_at_login varchar(500) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ended_at timestamptz,
    end_reason varchar(32),
    CONSTRAINT auth_sessions_pkey PRIMARY KEY (id),
    CONSTRAINT auth_sessions_agency_name_check CHECK (char_length(btrim(agency_name_at_login)) > 0),
    CONSTRAINT auth_sessions_expiry_check CHECK (expires_at > created_at),
    CONSTRAINT auth_sessions_seen_check CHECK (last_seen_at >= created_at AND last_seen_at <= expires_at),
    CONSTRAINT auth_sessions_end_check CHECK (
        (ended_at IS NULL AND end_reason IS NULL) OR
        (ended_at IS NOT NULL AND ended_at >= created_at AND end_reason IS NOT NULL
         AND end_reason = ANY (ARRAY['logout'::text, 'password_changed'::text, 'identity_changed'::text,
             'role_changed'::text, 'agency_changed'::text, 'account_deleted'::text, 'operator_revoked'::text]))
    )
);
CREATE INDEX IF NOT EXISTS auth_sessions_user_created_idx ON public.auth_sessions (user_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS auth_sessions_agency_created_idx ON public.auth_sessions (agency_id_at_login, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS auth_sessions_active_seen_idx ON public.auth_sessions (user_id, last_seen_at DESC) WHERE ended_at IS NULL;
CREATE INDEX IF NOT EXISTS auth_sessions_expiry_idx ON public.auth_sessions (expires_at);
CREATE INDEX IF NOT EXISTS auth_sessions_retention_idx ON public.auth_sessions (LEAST(expires_at, ended_at));

CREATE TABLE IF NOT EXISTS public.audit_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    schema_version integer NOT NULL DEFAULT 1,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    category varchar(16) NOT NULL,
    action varchar(64) NOT NULL,
    outcome varchar(16) NOT NULL,
    actor_kind varchar(16) NOT NULL,
    actor_user_id uuid,
    actor_role varchar(16),
    actor_agency_id uuid,
    actor_agency_name varchar(500),
    owner_user_id uuid,
    resource_agency_id uuid,
    resource_agency_name varchar(500),
    resource_type varchar(64),
    resource_id uuid,
    session_id uuid,
    request_id uuid,
    operation_id uuid,
    reason_code varchar(100),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    subject_hash varchar(64),
    ip_hash varchar(64),
    hash_key_version varchar(32),
    deduplication_key varchar(200) NOT NULL,
    CONSTRAINT audit_events_pkey PRIMARY KEY (id),
    CONSTRAINT audit_events_deduplication_key_key UNIQUE (deduplication_key),
    CONSTRAINT audit_events_version_check CHECK (schema_version = 1),
    CONSTRAINT audit_events_category_check CHECK (category = ANY (ARRAY['activity'::text, 'security'::text])),
    CONSTRAINT audit_events_action_check CHECK (action = ANY (ARRAY[
        'auth.login_succeeded'::text, 'auth.logout'::text, 'auth.login_failed'::text,
        'auth.captcha_rejected'::text, 'auth.captcha_unavailable'::text, 'auth.rate_limited'::text,
        'auth.authorization_denied'::text, 'auth.session_revoked'::text,
        'account.created'::text, 'account.updated'::text, 'account.deleted'::text,
        'account.password_changed'::text, 'account.role_changed'::text, 'account.agency_changed'::text,
        'work.created'::text, 'work.updated'::text, 'work.deleted'::text,
        'simulation.submitted'::text, 'simulation.started'::text, 'simulation.completed'::text,
        'simulation.failed'::text, 'supervision.detail_viewed'::text])),
    CONSTRAINT audit_events_action_category_check CHECK (
        (category = 'security') = (action = ANY (ARRAY['auth.login_failed'::text, 'auth.captcha_rejected'::text,
            'auth.captcha_unavailable'::text, 'auth.rate_limited'::text, 'auth.authorization_denied'::text]))
    ),
    CONSTRAINT audit_events_outcome_check CHECK (outcome = ANY (ARRAY['succeeded'::text, 'failed'::text, 'denied'::text])),
    CONSTRAINT audit_events_actor_check CHECK (
        (actor_kind = 'user' AND actor_user_id IS NOT NULL AND actor_role IS NOT NULL
         AND actor_role = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text, 'supervisor'::text])) OR
        (actor_kind = ANY (ARRAY['anonymous'::text, 'system'::text]) AND actor_user_id IS NULL
         AND actor_role IS NULL AND actor_agency_id IS NULL AND actor_agency_name IS NULL AND session_id IS NULL)
    ),
    CONSTRAINT audit_events_actor_agency_check CHECK ((actor_agency_id IS NULL) = (actor_agency_name IS NULL)),
    CONSTRAINT audit_events_resource_agency_check CHECK ((resource_agency_id IS NULL) = (resource_agency_name IS NULL)),
    CONSTRAINT audit_events_metadata_check CHECK (jsonb_typeof(metadata) = 'object' AND octet_length(metadata::text) <= 8192),
    CONSTRAINT audit_events_subject_hash_check CHECK (subject_hash IS NULL OR subject_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT audit_events_ip_hash_check CHECK (ip_hash IS NULL OR ip_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT audit_events_hash_version_check CHECK (
        ((subject_hash IS NOT NULL OR ip_hash IS NOT NULL) AND hash_key_version IS NOT NULL AND char_length(btrim(hash_key_version)) > 0)
        OR (subject_hash IS NULL AND ip_hash IS NULL AND hash_key_version IS NULL)
    ),
    CONSTRAINT audit_events_deduplication_check CHECK (char_length(btrim(deduplication_key)) > 0)
);
-- No event FK, including session_id: session cleanup cannot erase audit history.
CREATE INDEX IF NOT EXISTS audit_events_occurred_idx ON public.audit_events (occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_actor_idx ON public.audit_events (actor_user_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_owner_idx ON public.audit_events (owner_user_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_agency_idx ON public.audit_events (resource_agency_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_actor_agency_idx ON public.audit_events (actor_agency_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_resource_idx ON public.audit_events (resource_type, resource_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_session_idx ON public.audit_events (session_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_operation_idx ON public.audit_events (operation_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_retention_idx ON public.audit_events (category, occurred_at);

-- Null pairs identify historical/unrecorded context. No backfill is performed.
ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS agency_id_at_creation uuid;
ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS agency_name_at_creation varchar(500);
ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS started_at timestamptz;
ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS agency_id_at_creation uuid;
ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS agency_name_at_creation varchar(500);
ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS started_at timestamptz;
ALTER TABLE public.yearly_analysis ADD COLUMN IF NOT EXISTS agency_id_at_creation uuid;
ALTER TABLE public.yearly_analysis ADD COLUMN IF NOT EXISTS agency_name_at_creation varchar(500);
DO $contexts$
DECLARE target text;
BEGIN
    FOREACH target IN ARRAY ARRAY['prediction_runs', 'optimization_runs', 'yearly_analysis'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = ('public.' || target)::regclass
                       AND conname = target || '_agency_context_check') THEN
            EXECUTE format('ALTER TABLE public.%I ADD CONSTRAINT %I CHECK '
                || '((agency_id_at_creation IS NULL AND agency_name_at_creation IS NULL) OR '
                || '(agency_id_at_creation IS NOT NULL AND agency_name_at_creation IS NOT NULL '
                || 'AND char_length(btrim(agency_name_at_creation)) > 0))', target, target || '_agency_context_check');
        END IF;
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON public.%I (agency_id_at_creation, created_at DESC, id DESC)',
                       target || '_agency_created_idx', target);
    END LOOP;
END;
$contexts$;

CREATE OR REPLACE FUNCTION public.reject_audit_event_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    RAISE EXCEPTION 'Audit events are immutable' USING ERRCODE = '23514';
END;
$guard$;
DROP TRIGGER IF EXISTS audit_events_immutable ON public.audit_events;
CREATE TRIGGER audit_events_immutable BEFORE UPDATE ON public.audit_events
    FOR EACH ROW EXECUTE FUNCTION public.reject_audit_event_update();

CREATE OR REPLACE FUNCTION public.guard_auth_session_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.id, NEW.user_id, NEW.agency_id_at_login, NEW.agency_name_at_login, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.agency_id_at_login, OLD.agency_name_at_login, OLD.created_at, OLD.expires_at)
       OR NEW.last_seen_at < OLD.last_seen_at
       OR (OLD.ended_at IS NOT NULL AND ROW(NEW.ended_at, NEW.end_reason) IS DISTINCT FROM ROW(OLD.ended_at, OLD.end_reason)) THEN
        RAISE EXCEPTION 'Session identity, expiry and revocation are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
DROP TRIGGER IF EXISTS auth_sessions_guard ON public.auth_sessions;
CREATE TRIGGER auth_sessions_guard BEFORE UPDATE ON public.auth_sessions
    FOR EACH ROW EXECUTE FUNCTION public.guard_auth_session_update();

CREATE OR REPLACE FUNCTION public.guard_supervision_state_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.id, NEW.schema_version, NEW.installed_at) IS DISTINCT FROM ROW(OLD.id, OLD.schema_version, OLD.installed_at)
       OR (OLD.activated_at IS NOT NULL AND NEW.activated_at IS DISTINCT FROM OLD.activated_at) THEN
        RAISE EXCEPTION 'Supervision installation and activation history are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
DROP TRIGGER IF EXISTS supervision_state_guard ON public.supervision_state;
CREATE TRIGGER supervision_state_guard BEFORE UPDATE ON public.supervision_state
    FOR EACH ROW EXECUTE FUNCTION public.guard_supervision_state_update();

CREATE OR REPLACE FUNCTION public.guard_work_agency_context()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.agency_id_at_creation, NEW.agency_name_at_creation)
       IS DISTINCT FROM ROW(OLD.agency_id_at_creation, OLD.agency_name_at_creation) THEN
        RAISE EXCEPTION 'Work agency context is immutable, including legacy unknown context' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
DROP TRIGGER IF EXISTS prediction_runs_agency_context_guard ON public.prediction_runs;
CREATE TRIGGER prediction_runs_agency_context_guard BEFORE UPDATE ON public.prediction_runs
    FOR EACH ROW EXECUTE FUNCTION public.guard_work_agency_context();
DROP TRIGGER IF EXISTS optimization_runs_agency_context_guard ON public.optimization_runs;
CREATE TRIGGER optimization_runs_agency_context_guard BEFORE UPDATE ON public.optimization_runs
    FOR EACH ROW EXECUTE FUNCTION public.guard_work_agency_context();
DROP TRIGGER IF EXISTS yearly_analysis_agency_context_guard ON public.yearly_analysis;
CREATE TRIGGER yearly_analysis_agency_context_guard BEFORE UPDATE ON public.yearly_analysis
    FOR EACH ROW EXECUTE FUNCTION public.guard_work_agency_context();

REVOKE ALL ON public.audit_events, public.auth_sessions, public.supervision_state FROM PUBLIC;
REVOKE ALL ON public.audit_events, public.auth_sessions, public.supervision_state FROM elettra_audit_writer, elettra_audit_maintainer;
GRANT USAGE ON SCHEMA public TO elettra_audit_writer, elettra_audit_maintainer;
GRANT SELECT, INSERT ON public.audit_events, public.auth_sessions TO elettra_audit_writer;
GRANT UPDATE (last_seen_at, ended_at, end_reason) ON public.auth_sessions TO elettra_audit_writer;
GRANT SELECT ON public.supervision_state TO elettra_audit_writer;
GRANT SELECT, DELETE ON public.audit_events, public.auth_sessions TO elettra_audit_maintainer;
GRANT SELECT ON public.supervision_state TO elettra_audit_maintainer;
GRANT UPDATE (activated_at) ON public.supervision_state TO elettra_audit_maintainer;
REVOKE ALL ON FUNCTION public.reject_audit_event_update(), public.guard_auth_session_update(),
    public.guard_supervision_state_update(), public.guard_work_agency_context() FROM PUBLIC;

COMMIT;
