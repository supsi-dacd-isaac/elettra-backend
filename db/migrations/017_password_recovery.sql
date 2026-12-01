-- Recovery storage only. No accounts, credentials, sessions, history or work are rewritten.
-- Apply as the migration owner; assign new NOLOGIN groups to service logins separately.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;

DO $prerequisites$
BEGIN
    IF to_regclass('public.supervision_agency_provenance') IS NULL OR
       to_regclass('public.audit_events') IS NULL OR to_regclass('public.users') IS NULL THEN
        RAISE EXCEPTION 'Apply migrations through 016 before password recovery storage';
    END IF;
    IF (to_regclass('public.password_recovery_jobs') IS NULL) <>
       (to_regclass('public.password_reset_tokens') IS NULL) THEN
        RAISE EXCEPTION 'Partial password recovery storage requires operator review';
    END IF;
END;
$prerequisites$;

DO $roles$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['elettra_recovery_api','elettra_recovery_worker','elettra_recovery_maintainer'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', role_name);
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=role_name AND
                   (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
           OR EXISTS (SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=role_name) THEN
            RAISE EXCEPTION 'Recovery groups must be unprivileged NOLOGIN roles without inherited memberships';
        END IF;
    END LOOP;
END;
$roles$;


-- Additive, metadata-default column: existing application projections/INSERTs stay valid.
-- SECURITY INVOKER changes NEW only; no caller receives recovery-table rights.
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS password_recovery_generation BIGINT NOT NULL DEFAULT 0;
CREATE OR REPLACE FUNCTION public.guard_password_recovery_generation()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $generation$
BEGIN
    IF ROW(NEW.email,NEW.password_hash,NEW.role,NEW.company_id)
       IS DISTINCT FROM ROW(OLD.email,OLD.password_hash,OLD.role,OLD.company_id) THEN
        NEW.password_recovery_generation := OLD.password_recovery_generation + 1;
    ELSE
        NEW.password_recovery_generation := OLD.password_recovery_generation;
    END IF;
    RETURN NEW;
END;
$generation$;
REVOKE ALL ON FUNCTION public.guard_password_recovery_generation() FROM PUBLIC;
DROP TRIGGER IF EXISTS users_password_recovery_generation_guard ON public.users;
CREATE TRIGGER users_password_recovery_generation_guard BEFORE UPDATE ON public.users
    FOR EACH ROW EXECUTE FUNCTION public.guard_password_recovery_generation();

CREATE TABLE IF NOT EXISTS public.password_recovery_jobs (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    user_id UUID,
    purpose TEXT NOT NULL,
    state TEXT DEFAULT 'queued'::text NOT NULL,
    payload_ciphertext BYTEA,
    payload_nonce BYTEA,
    encryption_key_version VARCHAR(32),
    attempt_count INTEGER DEFAULT 0 NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    next_attempt_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
    prepared_at TIMESTAMP WITH TIME ZONE,
    lease_id UUID,
    lease_started_at TIMESTAMP WITH TIME ZONE,
    lease_expires_at TIMESTAMP WITH TIME ZONE,
    completed_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT password_recovery_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT password_recovery_jobs_purpose_check CHECK (purpose = ANY (ARRAY['reset_link'::text, 'password_changed_notice'::text])),
    CONSTRAINT password_recovery_jobs_state_check CHECK (state = ANY (ARRAY['queued'::text, 'processing'::text, 'retry'::text, 'sent'::text, 'discarded'::text, 'failed'::text, 'expired'::text])),
    CONSTRAINT password_recovery_jobs_lifetime_check CHECK (isfinite(created_at) AND isfinite(expires_at) AND expires_at = created_at + interval '15 minutes' AND isfinite(next_attempt_at) AND next_attempt_at >= created_at),
    CONSTRAINT password_recovery_jobs_attempts_check CHECK (attempt_count >= 0 AND attempt_count <= 3 AND (state <> ALL (ARRAY['queued'::text, 'retry'::text]) OR attempt_count < 3)),
    CONSTRAINT password_recovery_jobs_payload_check CHECK ((state = ANY (ARRAY['sent'::text, 'discarded'::text, 'failed'::text, 'expired'::text]) AND payload_ciphertext IS NULL AND payload_nonce IS NULL AND encryption_key_version IS NULL AND completed_at IS NOT NULL AND isfinite(completed_at) AND completed_at >= created_at) OR (state = ANY (ARRAY['queued'::text, 'processing'::text, 'retry'::text]) AND payload_ciphertext IS NOT NULL AND octet_length(payload_ciphertext) = 4112 AND payload_nonce IS NOT NULL AND octet_length(payload_nonce) = 12 AND encryption_key_version IS NOT NULL AND encryption_key_version ~ '^[A-Za-z0-9_-]{1,32}$'::text AND completed_at IS NULL)),
    CONSTRAINT password_recovery_jobs_lease_check CHECK ((state = 'processing'::text AND lease_id IS NOT NULL AND lease_started_at IS NOT NULL AND lease_expires_at IS NOT NULL AND isfinite(lease_started_at) AND isfinite(lease_expires_at) AND lease_started_at >= created_at AND lease_expires_at > lease_started_at AND lease_expires_at <= lease_started_at + interval '60 seconds' AND lease_expires_at <= expires_at AND attempt_count > 0) OR (state <> 'processing'::text AND lease_id IS NULL AND lease_started_at IS NULL AND lease_expires_at IS NULL)),
    CONSTRAINT password_recovery_jobs_prepared_check CHECK (prepared_at IS NULL OR (isfinite(prepared_at) AND prepared_at >= created_at AND prepared_at < expires_at)),
    CONSTRAINT password_recovery_jobs_owner_check CHECK (purpose = 'reset_link'::text OR user_id IS NOT NULL),
    CONSTRAINT password_recovery_jobs_user_fkey FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE,
    CONSTRAINT password_recovery_jobs_context_key UNIQUE (id, user_id, purpose, created_at, expires_at)
);


CREATE INDEX IF NOT EXISTS password_recovery_jobs_completed_idx ON public.password_recovery_jobs (completed_at, id) WHERE completed_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS password_recovery_jobs_expiry_idx ON public.password_recovery_jobs (expires_at, id);

CREATE INDEX IF NOT EXISTS password_recovery_jobs_lease_idx ON public.password_recovery_jobs (lease_expires_at, id) WHERE state = 'processing'::text;

CREATE INDEX IF NOT EXISTS password_recovery_jobs_ready_idx ON public.password_recovery_jobs (next_attempt_at, created_at, id) WHERE state = ANY (ARRAY['queued'::text, 'retry'::text]);

CREATE INDEX IF NOT EXISTS password_recovery_jobs_user_idx ON public.password_recovery_jobs (user_id, id) WHERE completed_at IS NULL;

CREATE TABLE IF NOT EXISTS public.password_reset_tokens (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    user_id UUID NOT NULL,
    job_id UUID NOT NULL,
    purpose TEXT DEFAULT 'reset_link'::text NOT NULL,
    token_hash BYTEA NOT NULL,
    credential_binding BYTEA NOT NULL,
    binding_key_version VARCHAR(32) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    consumed_at TIMESTAMP WITH TIME ZONE,
    invalidated_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT password_reset_tokens_pkey PRIMARY KEY (id),
    CONSTRAINT password_reset_tokens_digest_check CHECK (octet_length(token_hash) = 32),
    CONSTRAINT password_reset_tokens_binding_check CHECK (octet_length(credential_binding) = 32),
    CONSTRAINT password_reset_tokens_key_check CHECK (binding_key_version ~ '^[A-Za-z0-9_-]{1,32}$'::text),
    CONSTRAINT password_reset_tokens_purpose_check CHECK (purpose = 'reset_link'::text),
    CONSTRAINT password_reset_tokens_lifetime_check CHECK (isfinite(created_at) AND isfinite(expires_at) AND expires_at = created_at + interval '15 minutes'),
    CONSTRAINT password_reset_tokens_end_check CHECK ((consumed_at IS NULL OR (isfinite(consumed_at) AND consumed_at >= created_at AND consumed_at < expires_at)) AND (invalidated_at IS NULL OR (isfinite(invalidated_at) AND invalidated_at >= created_at)) AND (consumed_at IS NULL OR invalidated_at IS NULL)),
    CONSTRAINT password_reset_tokens_hash_key UNIQUE (token_hash),
    CONSTRAINT password_reset_tokens_job_key UNIQUE (job_id),
    CONSTRAINT password_reset_tokens_user_fkey FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE,
    CONSTRAINT password_reset_tokens_job_context_fkey FOREIGN KEY(job_id, user_id, purpose, created_at, expires_at) REFERENCES public.password_recovery_jobs (id, user_id, purpose, created_at, expires_at) ON DELETE CASCADE
);


CREATE INDEX IF NOT EXISTS password_reset_tokens_expiry_idx ON public.password_reset_tokens (expires_at, id);

CREATE INDEX IF NOT EXISTS password_reset_tokens_retention_idx ON public.password_reset_tokens (LEAST(expires_at, consumed_at, invalidated_at), id);

CREATE INDEX IF NOT EXISTS password_reset_tokens_user_idx ON public.password_reset_tokens (user_id, id) WHERE consumed_at IS NULL AND invalidated_at IS NULL;

CREATE OR REPLACE FUNCTION public.guard_password_reset_token()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.consumed_at IS NULL AND OLD.invalidated_at IS NULL AND OLD.expires_at > clock_timestamp()
           AND EXISTS (SELECT 1 FROM public.users WHERE id = OLD.user_id) THEN
            RAISE EXCEPTION 'Live recovery tokens cannot be deleted' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id, NEW.user_id, NEW.job_id, NEW.purpose, NEW.token_hash, NEW.credential_binding,
           NEW.binding_key_version, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.job_id, OLD.purpose, OLD.token_hash, OLD.credential_binding,
           OLD.binding_key_version, OLD.created_at, OLD.expires_at)
       OR (OLD.consumed_at IS NOT NULL AND NEW.consumed_at IS DISTINCT FROM OLD.consumed_at)
       OR (OLD.invalidated_at IS NOT NULL AND NEW.invalidated_at IS DISTINCT FROM OLD.invalidated_at)
       OR (NEW.consumed_at IS DISTINCT FROM OLD.consumed_at
           AND (clock_timestamp() >= OLD.expires_at OR NEW.consumed_at > clock_timestamp()))
       OR (NEW.invalidated_at IS DISTINCT FROM OLD.invalidated_at AND NEW.invalidated_at > clock_timestamp()) THEN
        RAISE EXCEPTION 'Recovery token identity and finalization are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_password_reset_token() FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.guard_password_recovery_job()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.expires_at > clock_timestamp()
           AND (OLD.user_id IS NULL OR EXISTS (SELECT 1 FROM public.users WHERE id = OLD.user_id)) THEN
            RAISE EXCEPTION 'Unexpired recovery jobs cannot be deleted' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id, NEW.user_id, NEW.purpose, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.purpose, OLD.created_at, OLD.expires_at)
       OR (OLD.state IN ('sent','discarded','failed','expired') AND NEW IS DISTINCT FROM OLD)
       OR (OLD.prepared_at IS NOT NULL AND NEW.prepared_at IS DISTINCT FROM OLD.prepared_at)
       OR (OLD.prepared_at IS NOT NULL AND NEW.state IN ('queued','processing','retry') AND
           ROW(NEW.payload_ciphertext,NEW.payload_nonce,NEW.encryption_key_version)
           IS DISTINCT FROM ROW(OLD.payload_ciphertext,OLD.payload_nonce,OLD.encryption_key_version)) THEN
        RAISE EXCEPTION 'Recovery job identity, prepared payload and terminal state are immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.lease_id IS NOT NULL AND NEW.lease_id IS DISTINCT FROM OLD.lease_id THEN
        IF NEW.state <> 'processing' OR NEW.attempt_count <> OLD.attempt_count + 1
           OR OLD.state NOT IN ('queued','retry','processing')
           OR (OLD.state = 'processing' AND OLD.lease_expires_at > clock_timestamp())
           OR OLD.expires_at <= clock_timestamp() OR OLD.next_attempt_at > clock_timestamp()
           OR NEW.lease_started_at > clock_timestamp() OR NEW.lease_expires_at <= clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid recovery job claim' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF NEW.attempt_count <> OLD.attempt_count
           OR (NEW.lease_id IS NOT DISTINCT FROM OLD.lease_id AND
               ROW(NEW.lease_started_at,NEW.lease_expires_at) IS DISTINCT FROM ROW(OLD.lease_started_at,OLD.lease_expires_at))
           OR (NEW.state IN ('sent','failed','retry') AND NEW.state IS DISTINCT FROM OLD.state
               AND (OLD.state <> 'processing' OR (OLD.lease_expires_at <= clock_timestamp()
                   AND NOT (NEW.state = 'failed' AND OLD.attempt_count = 3))))
           OR (OLD.state IN ('queued','retry') AND NEW IS DISTINCT FROM OLD AND NEW.state NOT IN ('discarded','expired')) THEN
            RAISE EXCEPTION 'Invalid recovery job transition or lease' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF (NEW.prepared_at IS DISTINCT FROM OLD.prepared_at AND
           (NEW.state <> 'processing' OR NEW.lease_expires_at <= clock_timestamp() OR NEW.prepared_at > clock_timestamp()))
       OR (NEW.state = 'expired' AND NEW.expires_at > clock_timestamp()) THEN
        RAISE EXCEPTION 'Invalid recovery job preparation or expiry' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_password_recovery_job() FROM PUBLIC;

DROP TRIGGER IF EXISTS password_recovery_jobs_guard ON public.password_recovery_jobs;
CREATE TRIGGER password_recovery_jobs_guard BEFORE UPDATE OR DELETE ON public.password_recovery_jobs
    FOR EACH ROW EXECUTE FUNCTION public.guard_password_recovery_job();

DROP TRIGGER IF EXISTS password_reset_tokens_guard ON public.password_reset_tokens;
CREATE TRIGGER password_reset_tokens_guard BEFORE UPDATE OR DELETE ON public.password_reset_tokens
    FOR EACH ROW EXECUTE FUNCTION public.guard_password_reset_token();

-- Exact expansion; old action/category pairs remain valid, with no audit-row backfill.
ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_action_check;
ALTER TABLE public.audit_events ADD CONSTRAINT audit_events_action_check CHECK (action = ANY (ARRAY['auth.login_succeeded'::text, 'auth.logout'::text, 'auth.login_failed'::text, 'auth.captcha_rejected'::text, 'auth.captcha_unavailable'::text, 'auth.rate_limited'::text, 'auth.authorization_denied'::text, 'auth.session_revoked'::text, 'account.created'::text, 'account.updated'::text, 'account.deleted'::text, 'account.password_changed'::text, 'account.role_changed'::text, 'account.agency_changed'::text, 'work.created'::text, 'work.updated'::text, 'work.deleted'::text, 'simulation.submitted'::text, 'simulation.started'::text, 'simulation.completed'::text, 'simulation.failed'::text, 'supervision.detail_viewed'::text, 'auth.password_reset_requested'::text, 'auth.password_reset_rejected'::text]));
ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_action_category_check;
ALTER TABLE public.audit_events ADD CONSTRAINT audit_events_action_category_check CHECK ((category = 'security') = (action = ANY (ARRAY['auth.login_failed'::text, 'auth.captcha_rejected'::text, 'auth.captcha_unavailable'::text, 'auth.rate_limited'::text, 'auth.authorization_denied'::text, 'auth.password_reset_requested'::text, 'auth.password_reset_rejected'::text])));


REVOKE ALL ON public.password_recovery_jobs, public.password_reset_tokens FROM PUBLIC, elettra_audit_writer, elettra_audit_maintainer, elettra_recovery_api, elettra_recovery_worker, elettra_recovery_maintainer;
GRANT USAGE ON SCHEMA public TO elettra_recovery_api, elettra_recovery_worker, elettra_recovery_maintainer;

GRANT SELECT (id, email, password_hash, role, company_id, password_recovery_generation) ON public.users TO elettra_recovery_api;

GRANT UPDATE (password_hash) ON public.users TO elettra_recovery_api;

GRANT SELECT ON public.password_reset_tokens TO elettra_recovery_api;

GRANT UPDATE (consumed_at, invalidated_at) ON public.password_reset_tokens TO elettra_recovery_api;

GRANT SELECT (id, user_id, purpose, state, attempt_count, created_at, expires_at, next_attempt_at, prepared_at, lease_id, lease_started_at, lease_expires_at, completed_at) ON public.password_recovery_jobs TO elettra_recovery_api;

GRANT INSERT (id, user_id, purpose, payload_ciphertext, payload_nonce, encryption_key_version, created_at, expires_at) ON public.password_recovery_jobs TO elettra_recovery_api;

GRANT UPDATE (state, payload_ciphertext, payload_nonce, encryption_key_version, completed_at, lease_id, lease_started_at, lease_expires_at) ON public.password_recovery_jobs TO elettra_recovery_api;

GRANT SELECT (id, email, password_hash, role, company_id, password_recovery_generation) ON public.users TO elettra_recovery_worker;

GRANT SELECT ON public.password_reset_tokens TO elettra_recovery_worker;

GRANT INSERT (id, user_id, job_id, purpose, token_hash, credential_binding, binding_key_version, created_at, expires_at) ON public.password_reset_tokens TO elettra_recovery_worker;

GRANT UPDATE (invalidated_at) ON public.password_reset_tokens TO elettra_recovery_worker;

GRANT SELECT ON public.password_recovery_jobs TO elettra_recovery_worker;

GRANT UPDATE (state, payload_ciphertext, payload_nonce, encryption_key_version, completed_at, lease_id, lease_started_at, lease_expires_at, attempt_count, next_attempt_at, prepared_at) ON public.password_recovery_jobs TO elettra_recovery_worker;

GRANT SELECT (id) ON public.users TO elettra_recovery_maintainer;

GRANT SELECT (id, user_id, job_id, created_at, expires_at, consumed_at, invalidated_at) ON public.password_reset_tokens TO elettra_recovery_maintainer;

GRANT DELETE ON public.password_reset_tokens TO elettra_recovery_maintainer;

GRANT SELECT (id, user_id, purpose, state, created_at, expires_at, completed_at) ON public.password_recovery_jobs TO elettra_recovery_maintainer;

GRANT DELETE ON public.password_recovery_jobs TO elettra_recovery_maintainer;

COMMIT;
