"""Storage vocabulary for email verification, separate from password reset."""

VERIFICATION_TABLE_NAMES = ('email_verification_accounts',
 'email_verification_requests',
 'email_verification_jobs',
 'email_verification_tokens')

VERIFICATION_ROLES = ('elettra_verification_api', 'elettra_verification_worker', 'elettra_verification_maintainer')

EMAIL_VERIFICATION_ACCOUNTS_CHECKS = {'email_verification_accounts_state_check': "(state = ANY (ARRAY['legacy_active'::text, "
                                            "'verified_active'::text, 'operator_exempt'::text]))",
 'email_verification_accounts_time_check': "(isfinite(recorded_at) AND (((state = 'verified_active'::text) "
                                           'AND (verified_at IS NOT NULL) AND isfinite(verified_at) AND '
                                           '(verified_at <= recorded_at)) OR ((state <> '
                                           "'verified_active'::text) AND (verified_at IS NULL))))",
 'email_verification_accounts_email_check': "((state = 'legacy_active'::text) OR ((length(email) >= 3) AND "
                                            '(length(email) <= 320)))'}

EMAIL_VERIFICATION_REQUESTS_CHECKS = {'email_verification_requests_purpose_check': "(purpose = ANY (ARRAY['registration'::text, "
                                              "'email_change'::text, 'invitation'::text]))",
 'email_verification_requests_owner_check': "(((purpose = 'registration'::text) AND (agency_id IS NOT NULL) "
                                            'AND (requested_role IS NOT NULL) AND (user_id IS NULL) AND '
                                            "(inviter_id IS NULL) AND (requested_role = 'analyst'::text)) OR "
                                            "((purpose = 'email_change'::text) AND (user_id IS NOT NULL) AND "
                                            '(inviter_id IS NULL) AND (requested_role IS NULL) AND '
                                            '(credential_binding IS NOT NULL)) OR ((purpose = '
                                            "'invitation'::text) AND (requested_role IS NOT NULL) AND "
                                            '(user_id IS NULL) AND (inviter_id IS NOT NULL) AND (agency_id '
                                            "IS NOT NULL) AND (requested_role = ANY (ARRAY['admin'::text, "
                                            "'analyst'::text, 'viewer'::text])) AND (credential_binding IS "
                                            'NOT NULL)))',
 'email_verification_requests_binding_check': '((octet_length(email_hash) = 32) AND ((credential_binding IS '
                                              'NULL) OR (octet_length(credential_binding) = 32)) AND '
                                              '((binding_key_version)::text ~ '
                                              "'^[A-Za-z0-9_-]{1,32}$'::text))",
 'email_verification_requests_lifetime_check': '(isfinite(created_at) AND isfinite(expires_at) AND '
                                               "(expires_at = (created_at + '24:00:00'::interval)))",
 'email_verification_requests_end_check': '(((consumed_at IS NULL) OR (isfinite(consumed_at) AND '
                                          '(consumed_at >= created_at) AND (consumed_at < expires_at))) AND '
                                          '((invalidated_at IS NULL) OR (isfinite(invalidated_at) AND '
                                          '(invalidated_at >= created_at))) AND ((consumed_at IS NULL) OR '
                                          '(invalidated_at IS NULL)))',
 'email_verification_requests_payload_check': '(((consumed_at IS NULL) AND (invalidated_at IS NULL) AND '
                                              '(payload_ciphertext IS NOT NULL) AND '
                                              '(octet_length(payload_ciphertext) = 4112) AND (payload_nonce '
                                              'IS NOT NULL) AND (octet_length(payload_nonce) = 12) AND '
                                              '(encryption_key_version IS NOT NULL) AND '
                                              '((encryption_key_version)::text ~ '
                                              "'^[A-Za-z0-9_-]{1,32}$'::text)) OR (((consumed_at IS NOT "
                                              'NULL) OR (invalidated_at IS NOT NULL)) AND '
                                              '(payload_ciphertext IS NULL) AND (payload_nonce IS NULL) AND '
                                              '(encryption_key_version IS NULL)))'}

EMAIL_VERIFICATION_JOBS_CHECKS = {'email_verification_jobs_purpose_check': "(purpose = ANY (ARRAY['registration'::text, 'email_change'::text, "
                                          "'invitation'::text]))",
 'email_verification_jobs_delivery_check': "((delivery_kind = 'verification_link'::text) OR ((delivery_kind "
                                           "= 'email_changed_notice'::text) AND (purpose = "
                                           "'email_change'::text) AND (request_id IS NOT NULL)))",
 'email_verification_jobs_state_check': "(state = ANY (ARRAY['queued'::text, 'processing'::text, "
                                        "'retry'::text, 'sent'::text, 'discarded'::text, 'failed'::text, "
                                        "'expired'::text]))",
 'email_verification_jobs_lifetime_check': '(isfinite(request_created_at) AND isfinite(created_at) AND '
                                           'isfinite(expires_at) AND (created_at >= request_created_at) AND '
                                           '(created_at < expires_at) AND (expires_at = (request_created_at '
                                           "+ '24:00:00'::interval)) AND isfinite(next_attempt_at) AND "
                                           '(next_attempt_at >= created_at))',
 'email_verification_jobs_attempts_check': '((attempt_count >= 0) AND (attempt_count <= 3) AND ((state <> '
                                           "ALL (ARRAY['queued'::text, 'retry'::text])) OR (attempt_count < "
                                           '3)))',
 'email_verification_jobs_payload_check': "(((state = ANY (ARRAY['sent'::text, 'discarded'::text, "
                                          "'failed'::text, 'expired'::text])) AND (payload_ciphertext IS "
                                          'NULL) AND (payload_nonce IS NULL) AND (encryption_key_version IS '
                                          'NULL) AND (completed_at IS NOT NULL) AND isfinite(completed_at) '
                                          'AND (completed_at >= created_at)) OR ((state = ANY '
                                          "(ARRAY['queued'::text, 'processing'::text, 'retry'::text])) AND "
                                          '(payload_ciphertext IS NOT NULL) AND '
                                          '(octet_length(payload_ciphertext) = 4112) AND (payload_nonce IS '
                                          'NOT NULL) AND (octet_length(payload_nonce) = 12) AND '
                                          '(encryption_key_version IS NOT NULL) AND '
                                          "((encryption_key_version)::text ~ '^[A-Za-z0-9_-]{1,32}$'::text) "
                                          'AND (completed_at IS NULL)))',
 'email_verification_jobs_lease_check': "(((state = 'processing'::text) AND (lease_id IS NOT NULL) AND "
                                        '(lease_started_at IS NOT NULL) AND (lease_expires_at IS NOT NULL) '
                                        'AND isfinite(lease_started_at) AND isfinite(lease_expires_at) AND '
                                        '(lease_started_at >= created_at) AND (lease_expires_at > '
                                        'lease_started_at) AND (lease_expires_at <= (lease_started_at + '
                                        "'00:01:00'::interval)) AND (lease_expires_at <= expires_at) AND "
                                        "(attempt_count > 0)) OR ((state <> 'processing'::text) AND "
                                        '(lease_id IS NULL) AND (lease_started_at IS NULL) AND '
                                        '(lease_expires_at IS NULL)))',
 'email_verification_jobs_prepared_check': '((prepared_at IS NULL) OR (isfinite(prepared_at) AND '
                                           '(prepared_at >= created_at) AND (prepared_at < expires_at)))'}

EMAIL_VERIFICATION_TOKENS_CHECKS = {'email_verification_tokens_purpose_check': "(purpose = ANY (ARRAY['registration'::text, "
                                            "'email_change'::text, 'invitation'::text]))",
 'email_verification_tokens_delivery_check': "(delivery_kind = 'verification_link'::text)",
 'email_verification_tokens_binding_check': '((octet_length(token_hash) = 32) AND '
                                            '(octet_length(credential_binding) = 32) AND '
                                            "((binding_key_version)::text ~ '^[A-Za-z0-9_-]{1,32}$'::text))",
 'email_verification_tokens_lifetime_check': '(isfinite(created_at) AND isfinite(expires_at) AND (expires_at '
                                             '> created_at) AND (expires_at <= (created_at + '
                                             "'24:00:00'::interval)))",
 'email_verification_tokens_end_check': '(((consumed_at IS NULL) OR (isfinite(consumed_at) AND (consumed_at '
                                        '>= created_at) AND (consumed_at < expires_at))) AND '
                                        '((invalidated_at IS NULL) OR (isfinite(invalidated_at) AND '
                                        '(invalidated_at >= created_at))) AND ((consumed_at IS NULL) OR '
                                        '(invalidated_at IS NULL)))'}

GUARD_BODIES = {
    'guard_email_verification_accounts': """
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM public.users WHERE id = OLD.user_id) THEN
            RAISE EXCEPTION 'Email identity cannot be deleted for a live account' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF NEW.state = 'legacy_active' AND (TG_OP = 'INSERT' OR NEW IS DISTINCT FROM OLD) THEN
        RAISE EXCEPTION 'Legacy email exemption belongs only to the migration snapshot' USING ERRCODE = '23514';
    END IF;
    IF NEW.state = 'operator_exempt' AND NOT pg_has_role(current_user,
       (SELECT relowner FROM pg_class WHERE oid='public.email_verification_accounts'::regclass),'MEMBER') THEN
        RAISE EXCEPTION 'Operator exemption requires the migration operator' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.recorded_at < OLD.recorded_at) THEN
        RAISE EXCEPTION 'Email identity cannot be reassigned or backdated' USING ERRCODE = '23514';
    END IF;
    IF NEW.email IS DISTINCT FROM (SELECT email FROM public.users WHERE id=NEW.user_id)
       OR NEW.recorded_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Email identity must match its account and database clock' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
""",
    'guard_email_verification_requests': """
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF EXISTS(SELECT 1 FROM public.users WHERE id=OLD.user_id)
           AND EXISTS(SELECT 1 FROM public.email_verification_jobs
             WHERE request_id=OLD.id AND delivery_kind='email_changed_notice'
               AND state IN ('queued','retry','processing') AND expires_at>clock_timestamp()) THEN
            RAISE EXCEPTION 'Pending address-change notification must be preserved' USING ERRCODE='23514';
        END IF;
        IF OLD.expires_at > clock_timestamp() AND OLD.consumed_at IS NULL AND OLD.invalidated_at IS NULL
           AND (OLD.user_id IS NULL OR EXISTS(SELECT 1 FROM public.users WHERE id=OLD.user_id))
           AND (OLD.inviter_id IS NULL OR EXISTS(SELECT 1 FROM public.users WHERE id=OLD.inviter_id))
           AND (OLD.agency_id IS NULL OR EXISTS(SELECT 1 FROM public.gtfs_agencies WHERE id=OLD.agency_id)) THEN
            RAISE EXCEPTION 'Live email request cannot be deleted' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id,NEW.purpose,NEW.user_id,NEW.inviter_id,NEW.agency_id,NEW.requested_role,NEW.email_hash,
           NEW.credential_binding,NEW.binding_key_version,NEW.created_at,NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id,OLD.purpose,OLD.user_id,OLD.inviter_id,OLD.agency_id,OLD.requested_role,OLD.email_hash,
           OLD.credential_binding,OLD.binding_key_version,OLD.created_at,OLD.expires_at)
       OR OLD.consumed_at IS NOT NULL OR OLD.invalidated_at IS NOT NULL
       OR (NEW.consumed_at IS NULL AND NEW.invalidated_at IS NULL AND
           ROW(NEW.payload_ciphertext,NEW.payload_nonce,NEW.encryption_key_version)
           IS DISTINCT FROM ROW(OLD.payload_ciphertext,OLD.payload_nonce,OLD.encryption_key_version)) THEN
        RAISE EXCEPTION 'Email request identity and terminal state are immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.consumed_at > clock_timestamp() OR NEW.invalidated_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Proof finalization cannot be in the future' USING ERRCODE='23514';
    END IF;
    IF OLD.expires_at > clock_timestamp() AND OLD.consumed_at IS NULL AND OLD.invalidated_at IS NULL
       AND NOT has_column_privilege(current_user,'public.email_verification_requests','email_hash','INSERT') THEN
        RAISE EXCEPTION 'Maintenance cannot finalize a live registration' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
""",
    'guard_email_verification_jobs': """
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.expires_at > clock_timestamp() AND (
           (OLD.request_id IS NULL AND OLD.state NOT IN ('sent','discarded','failed','expired'))
           OR (OLD.delivery_kind='email_changed_notice' AND OLD.state IN ('queued','retry','processing')
               AND EXISTS(SELECT 1 FROM public.email_verification_requests WHERE id=OLD.request_id))
           OR (EXISTS(SELECT 1 FROM public.email_verification_requests WHERE id=OLD.request_id
                       AND consumed_at IS NULL AND invalidated_at IS NULL)
               AND (OLD.state NOT IN ('sent','discarded','failed','expired')
                    OR EXISTS(SELECT 1 FROM public.email_verification_tokens WHERE job_id=OLD.id
                         AND consumed_at IS NULL AND invalidated_at IS NULL AND expires_at>clock_timestamp())))) THEN
            RAISE EXCEPTION 'Live verification job cannot be deleted' USING ERRCODE='23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id, NEW.request_id, NEW.purpose, NEW.delivery_kind, NEW.request_created_at, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.request_id, OLD.purpose, OLD.delivery_kind, OLD.request_created_at, OLD.created_at, OLD.expires_at)
       OR (OLD.state IN ('sent','discarded','failed','expired') AND NEW IS DISTINCT FROM OLD)
       OR (OLD.prepared_at IS NOT NULL AND NEW.prepared_at IS DISTINCT FROM OLD.prepared_at)
       OR (OLD.prepared_at IS NOT NULL AND NEW.state IN ('queued','processing','retry') AND
           ROW(NEW.payload_ciphertext,NEW.payload_nonce,NEW.encryption_key_version)
           IS DISTINCT FROM ROW(OLD.payload_ciphertext,OLD.payload_nonce,OLD.encryption_key_version)) THEN
        RAISE EXCEPTION 'Verification job identity, prepared payload and terminal state are immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.lease_id IS NOT NULL AND NEW.lease_id IS DISTINCT FROM OLD.lease_id THEN
        IF NEW.state <> 'processing' OR NEW.attempt_count <> OLD.attempt_count + 1
           OR OLD.state NOT IN ('queued','retry','processing')
           OR (OLD.state = 'processing' AND OLD.lease_expires_at > clock_timestamp())
           OR OLD.expires_at <= clock_timestamp() OR OLD.next_attempt_at > clock_timestamp()
           OR NEW.lease_started_at > clock_timestamp() OR NEW.lease_expires_at <= clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid verification job claim' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF NEW.attempt_count <> OLD.attempt_count
           OR (NEW.lease_id IS NOT DISTINCT FROM OLD.lease_id AND
               ROW(NEW.lease_started_at,NEW.lease_expires_at) IS DISTINCT FROM ROW(OLD.lease_started_at,OLD.lease_expires_at))
           OR (NEW.state IN ('sent','failed','retry') AND NEW.state IS DISTINCT FROM OLD.state
               AND (OLD.state <> 'processing' OR (OLD.lease_expires_at <= clock_timestamp()
                   AND NOT (NEW.state = 'failed' AND OLD.attempt_count = 3))))
           OR (OLD.state IN ('queued','retry') AND NEW IS DISTINCT FROM OLD AND NEW.state NOT IN ('discarded','expired')) THEN
            RAISE EXCEPTION 'Invalid verification job transition or lease' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF (NEW.prepared_at IS DISTINCT FROM OLD.prepared_at AND
           (NEW.state <> 'processing' OR NEW.lease_expires_at <= clock_timestamp() OR NEW.prepared_at > clock_timestamp()))
       OR (NEW.state = 'expired' AND NEW.expires_at > clock_timestamp()) THEN
        RAISE EXCEPTION 'Invalid verification job preparation or expiry' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
""",
    'guard_email_verification_tokens': """
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.expires_at > clock_timestamp() AND OLD.consumed_at IS NULL AND OLD.invalidated_at IS NULL
          AND EXISTS(SELECT 1 FROM public.email_verification_requests WHERE id=OLD.request_id
                     AND consumed_at IS NULL AND invalidated_at IS NULL) THEN
            RAISE EXCEPTION 'Live email proof cannot be deleted' USING ERRCODE='23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id,NEW.request_id,NEW.job_id,NEW.purpose,NEW.delivery_kind,NEW.token_hash,NEW.credential_binding,
           NEW.binding_key_version,NEW.created_at,NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id,OLD.request_id,OLD.job_id,OLD.purpose,OLD.delivery_kind,OLD.token_hash,OLD.credential_binding,
           OLD.binding_key_version,OLD.created_at,OLD.expires_at)
       OR OLD.consumed_at IS NOT NULL OR OLD.invalidated_at IS NOT NULL THEN
        RAISE EXCEPTION 'Email proof identity and terminal state are immutable' USING ERRCODE='23514';
    END IF;
    IF NEW.consumed_at > clock_timestamp() OR NEW.invalidated_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Proof finalization cannot be in the future' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
""",
}

TRIGGER_TYPES = {'email_verification_accounts': 31,
 'email_verification_requests': 27,
 'email_verification_jobs': 27,
 'email_verification_tokens': 27}

ROLE_PERMISSIONS = {'elettra_verification_api': {'users': {'select': ('id',
                                                   'email',
                                                   'password_hash',
                                                   'role',
                                                   'company_id',
                                                   'password_recovery_generation')},
                              'gtfs_agencies': {'select': ('id',)},
                              'email_verification_accounts': {'select': '*',
                                                              'insert': ('user_id',
                                                                         'email',
                                                                         'state',
                                                                         'verified_at',
                                                                         'recorded_at'),
                                                              'update': ('email',
                                                                         'state',
                                                                         'verified_at',
                                                                         'recorded_at')},
                              'email_verification_requests': {'select': '*',
                                                              'insert': ('id',
                                                                         'purpose',
                                                                         'user_id',
                                                                         'inviter_id',
                                                                         'agency_id',
                                                                         'requested_role',
                                                                         'email_hash',
                                                                         'credential_binding',
                                                                         'binding_key_version',
                                                                         'payload_ciphertext',
                                                                         'payload_nonce',
                                                                         'encryption_key_version',
                                                                         'created_at',
                                                                         'expires_at'),
                                                              'update': ('consumed_at',
                                                                         'invalidated_at',
                                                                         'payload_ciphertext',
                                                                         'payload_nonce',
                                                                         'encryption_key_version')},
                              'email_verification_jobs': {'select': ('id',
                                                                     'request_id',
                                                                     'purpose',
                                                                     'delivery_kind',
                                                                     'request_created_at',
                                                                     'state',
                                                                     'attempt_count',
                                                                     'created_at',
                                                                     'expires_at',
                                                                     'next_attempt_at',
                                                                     'prepared_at',
                                                                     'lease_id',
                                                                     'lease_started_at',
                                                                     'lease_expires_at',
                                                                     'completed_at'),
                                                          'insert': ('id',
                                                                     'request_id',
                                                                     'purpose',
                                                                     'delivery_kind',
                                                                     'request_created_at',
                                                                     'payload_ciphertext',
                                                                     'payload_nonce',
                                                                     'encryption_key_version',
                                                                     'created_at',
                                                                     'expires_at'),
                                                          'update': ('state',
                                                                     'payload_ciphertext',
                                                                     'payload_nonce',
                                                                     'encryption_key_version',
                                                                     'completed_at',
                                                                     'lease_id',
                                                                     'lease_started_at',
                                                                     'lease_expires_at')},
                              'email_verification_tokens': {'select': '*',
                                                            'update': ('consumed_at', 'invalidated_at')}},
 'elettra_verification_worker': {'users': {'select': ('id',
                                                      'email',
                                                      'password_hash',
                                                      'role',
                                                      'company_id',
                                                      'password_recovery_generation')},
                                 'gtfs_agencies': {'select': ('id',)},
                                 'email_verification_accounts': {'select': ('user_id',
                                                                            'email',
                                                                            'state',
                                                                            'verified_at')},
                                 'email_verification_requests': {'select': '*'},
                                 'email_verification_jobs': {'select': '*',
                                                             'update': ('state',
                                                                        'payload_ciphertext',
                                                                        'payload_nonce',
                                                                        'encryption_key_version',
                                                                        'completed_at',
                                                                        'lease_id',
                                                                        'lease_started_at',
                                                                        'lease_expires_at',
                                                                        'attempt_count',
                                                                        'next_attempt_at',
                                                                        'prepared_at')},
                                 'email_verification_tokens': {'select': '*',
                                                               'insert': ('id',
                                                                          'request_id',
                                                                          'job_id',
                                                                          'purpose',
                                                                          'delivery_kind',
                                                                          'token_hash',
                                                                          'credential_binding',
                                                                          'binding_key_version',
                                                                          'created_at',
                                                                          'expires_at'),
                                                               'update': ('invalidated_at',)}},
 'elettra_verification_maintainer': {'users': {'select': ('id',)},
                                     'gtfs_agencies': {'select': ('id',)},
                                     'email_verification_accounts': {},
                                     'email_verification_requests': {'select': ('id',
                                                                                'user_id',
                                                                                'inviter_id',
                                                                                'agency_id',
                                                                                'created_at',
                                                                                'expires_at',
                                                                                'consumed_at',
                                                                                'invalidated_at'),
                                                                     'delete': True,
                                                                     'update': ('consumed_at',
                                                                                'invalidated_at',
                                                                                'payload_ciphertext',
                                                                                'payload_nonce',
                                                                                'encryption_key_version')},
                                     'email_verification_jobs': {'select': ('id',
                                                                            'request_id',
                                                                            'state',
                                                                            'created_at',
                                                                            'expires_at',
                                                                            'completed_at',
                                                                            'delivery_kind'),
                                                                 'delete': True},
                                     'email_verification_tokens': {'select': ('id',
                                                                              'request_id',
                                                                              'created_at',
                                                                              'expires_at',
                                                                              'consumed_at',
                                                                              'invalidated_at',
                                                                              'job_id'),
                                                                   'delete': True}}}
