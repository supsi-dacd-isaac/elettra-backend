"""Migration-017 storage vocabulary; no recovery endpoints or mail delivery."""

RECOVERY_TABLE_NAMES = ('password_recovery_jobs', 'password_reset_tokens')
RECOVERY_ROLES = ('elettra_recovery_api', 'elettra_recovery_worker', 'elettra_recovery_maintainer')
RECOVERY_SECURITY_ACTIONS = ('auth.password_reset_requested', 'auth.password_reset_rejected')
JOB_PURPOSES = ('reset_link', 'password_changed_notice')
JOB_STATES = ('queued', 'processing', 'retry', 'sent', 'discarded', 'failed', 'expired')
TERMINAL_STATES = ('sent', 'discarded', 'failed', 'expired')

# Canonical PostgreSQL check expressions are shared by ORM/catalogue validation.
# The SQL integration files remain explicit, independently executable artifacts.
TOKEN_CHECKS = {'password_reset_tokens_digest_check': '(octet_length(token_hash) = 32)',
 'password_reset_tokens_binding_check': '(octet_length(credential_binding) = 32)',
 'password_reset_tokens_key_check': "((binding_key_version)::text ~ '^[A-Za-z0-9_-]{1,32}$'::text)",
 'password_reset_tokens_purpose_check': "(purpose = 'reset_link'::text)",
 'password_reset_tokens_lifetime_check': '(isfinite(created_at) AND isfinite(expires_at) AND (expires_at = '
                                         "(created_at + '00:15:00'::interval)))",
 'password_reset_tokens_end_check': '(((consumed_at IS NULL) OR (isfinite(consumed_at) AND (consumed_at >= '
                                    'created_at) AND (consumed_at < expires_at))) AND ((invalidated_at IS NULL) '
                                    'OR (isfinite(invalidated_at) AND (invalidated_at >= created_at))) AND '
                                    '((consumed_at IS NULL) OR (invalidated_at IS NULL)))'}
JOB_CHECKS = {'password_recovery_jobs_purpose_check': "(purpose = ANY (ARRAY['reset_link'::text, "
                                         "'password_changed_notice'::text]))",
 'password_recovery_jobs_state_check': "(state = ANY (ARRAY['queued'::text, 'processing'::text, 'retry'::text, "
                                       "'sent'::text, 'discarded'::text, 'failed'::text, 'expired'::text]))",
 'password_recovery_jobs_lifetime_check': '(isfinite(created_at) AND isfinite(expires_at) AND (expires_at = '
                                          "(created_at + '00:15:00'::interval)) AND isfinite(next_attempt_at) AND "
                                          '(next_attempt_at >= created_at))',
 'password_recovery_jobs_attempts_check': '((attempt_count >= 0) AND (attempt_count <= 3) AND ((state <> ALL '
                                          "(ARRAY['queued'::text, 'retry'::text])) OR (attempt_count < 3)))",
 'password_recovery_jobs_payload_check': "(((state = ANY (ARRAY['sent'::text, 'discarded'::text, 'failed'::text, "
                                         "'expired'::text])) AND (payload_ciphertext IS NULL) AND (payload_nonce "
                                         'IS NULL) AND (encryption_key_version IS NULL) AND (completed_at IS NOT '
                                         'NULL) AND isfinite(completed_at) AND (completed_at >= created_at)) OR '
                                         "((state = ANY (ARRAY['queued'::text, 'processing'::text, "
                                         "'retry'::text])) AND (payload_ciphertext IS NOT NULL) AND "
                                         '(octet_length(payload_ciphertext) = 4112) AND (payload_nonce IS NOT '
                                         'NULL) AND (octet_length(payload_nonce) = 12) AND '
                                         '(encryption_key_version IS NOT NULL) AND '
                                         "((encryption_key_version)::text ~ '^[A-Za-z0-9_-]{1,32}$'::text) AND "
                                         '(completed_at IS NULL)))',
 'password_recovery_jobs_lease_check': "(((state = 'processing'::text) AND (lease_id IS NOT NULL) AND "
                                       '(lease_started_at IS NOT NULL) AND (lease_expires_at IS NOT NULL) AND '
                                       'isfinite(lease_started_at) AND isfinite(lease_expires_at) AND '
                                       '(lease_started_at >= created_at) AND (lease_expires_at > '
                                       'lease_started_at) AND (lease_expires_at <= (lease_started_at + '
                                       "'00:01:00'::interval)) AND (lease_expires_at <= expires_at) AND "
                                       "(attempt_count > 0)) OR ((state <> 'processing'::text) AND (lease_id IS "
                                       'NULL) AND (lease_started_at IS NULL) AND (lease_expires_at IS NULL)))',
 'password_recovery_jobs_prepared_check': '((prepared_at IS NULL) OR (isfinite(prepared_at) AND (prepared_at >= '
                                          'created_at) AND (prepared_at < expires_at)))',
 'password_recovery_jobs_owner_check': "((purpose = 'reset_link'::text) OR (user_id IS NOT NULL))"}

TOKEN_UPDATES = ('consumed_at', 'invalidated_at')
TOKEN_INSERTS = ('id', 'user_id', 'job_id', 'purpose', 'token_hash', 'credential_binding', 'binding_key_version', 'created_at', 'expires_at')
JOB_INSERTS = ('id', 'user_id', 'purpose', 'payload_ciphertext', 'payload_nonce', 'encryption_key_version', 'created_at', 'expires_at')
JOB_CANCEL_UPDATES = ('state', 'payload_ciphertext', 'payload_nonce', 'encryption_key_version', 'completed_at', 'lease_id', 'lease_started_at', 'lease_expires_at')
JOB_WORKER_UPDATES = (*JOB_CANCEL_UPDATES, 'attempt_count', 'next_attempt_at', 'prepared_at')
USER_READS = ('id', 'email', 'password_hash', 'role', 'company_id', 'password_recovery_generation')
MAINTAINER_READS = {
    'password_reset_tokens': ('id', 'user_id', 'job_id', 'created_at', 'expires_at', 'consumed_at', 'invalidated_at'),
    'password_recovery_jobs': ('id', 'user_id', 'purpose', 'state', 'created_at', 'expires_at', 'completed_at'),
}
JOB_METADATA_READS = ('id', 'user_id', 'purpose', 'state', 'attempt_count', 'created_at', 'expires_at',
                      'next_attempt_at', 'prepared_at', 'lease_id', 'lease_started_at', 'lease_expires_at', 'completed_at')
# '*' means all columns, never unrestricted table mutation/DDL.
ROLE_PERMISSIONS = {
    'elettra_recovery_api': {
        'users': {'select': USER_READS, 'update': ('password_hash',)},
        'password_reset_tokens': {'select': '*', 'update': TOKEN_UPDATES},
        'password_recovery_jobs': {'select': JOB_METADATA_READS, 'insert': JOB_INSERTS, 'update': JOB_CANCEL_UPDATES},
    },
    'elettra_recovery_worker': {
        'users': {'select': USER_READS},
        'password_reset_tokens': {'select': '*', 'insert': TOKEN_INSERTS, 'update': ('invalidated_at',)},
        'password_recovery_jobs': {'select': '*', 'update': JOB_WORKER_UPDATES},
    },
    'elettra_recovery_maintainer': {
        'users': {'select': ('id',)},
        **{table: {'select': columns, 'delete': True} for table, columns in MAINTAINER_READS.items()},
    },
}

GUARD_BODIES = {
    'guard_password_reset_token': """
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
""",
    'guard_password_recovery_job': """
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
""",
}

GENERATION_GUARD_BODY = 'BEGIN\n    IF ROW(NEW.email,NEW.password_hash,NEW.role,NEW.company_id)\n       IS DISTINCT FROM ROW(OLD.email,OLD.password_hash,OLD.role,OLD.company_id) THEN\n        NEW.password_recovery_generation := OLD.password_recovery_generation + 1;\n    ELSE\n        NEW.password_recovery_generation := OLD.password_recovery_generation;\n    END IF;\n    RETURN NEW;\nEND;\n'
