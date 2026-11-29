-- Emergency restore/rollback preparation, migration owner only.
-- On the SAME connection, explicitly set:
-- SET elettra.restore_ack = 'revoke-restored-sessions';
-- One transaction revokes at most 1000 active rows, with matching audit events.
-- Repeat until more_possible=false, before opening traffic; rotate JWT keys too.
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL statement_timeout = '60s';
SET LOCAL lock_timeout = '5s';
DO $operator$
BEGIN
    IF current_setting('elettra.restore_ack', true) IS DISTINCT FROM 'revoke-restored-sessions' THEN
        RAISE EXCEPTION 'Explicit restore session-revocation acknowledgement is required';
    END IF;
    IF NOT pg_has_role(current_user,
        (SELECT relowner FROM pg_class WHERE oid='public.auth_sessions'::regclass), 'MEMBER') THEN
        RAISE EXCEPTION 'Restore session revocation requires the migration owner';
    END IF;
END;
$operator$;
WITH operation AS MATERIALIZED (SELECT gen_random_uuid() AS id),
candidates AS MATERIALIZED (
    SELECT id FROM public.auth_sessions WHERE ended_at IS NULL
    ORDER BY created_at,id LIMIT 1000
), revoked AS (
    UPDATE public.auth_sessions s
    SET ended_at=clock_timestamp(), end_reason='operator_revoked'
    FROM candidates c WHERE s.id=c.id AND s.ended_at IS NULL
    RETURNING s.id,s.user_id,s.agency_id_at_login,s.agency_name_at_login
), recorded AS (
    INSERT INTO public.audit_events(category,action,outcome,actor_kind,owner_user_id,
        resource_agency_id,resource_agency_name,resource_type,resource_id,operation_id,
        reason_code,deduplication_key,metadata)
    SELECT 'activity','auth.session_revoked','succeeded','system',r.user_id,
        r.agency_id_at_login,r.agency_name_at_login,'auth_session',r.id,o.id,
        'operator_restore','operator-restore:'||o.id::text||':'||r.id::text,
        '{"reason":"restore_or_rollback"}'::jsonb
    FROM revoked r CROSS JOIN operation o RETURNING id
)
SELECT operation.id AS operation_id,(SELECT count(*) FROM recorded) AS revoked_sessions,
       (SELECT count(*) FROM candidates)=1000 AS more_possible
FROM operation;
-- A restore may have lost observations after its backup. Earlier restored rows
-- remain visible, but their completeness must not be inferred from retention.
UPDATE public.supervision_state SET
    activity_history_from=GREATEST(activity_history_from,clock_timestamp()),
    security_history_from=GREATEST(security_history_from,clock_timestamp()),
    sessions_history_from=GREATEST(sessions_history_from,clock_timestamp())
WHERE id=true;
COMMIT;
