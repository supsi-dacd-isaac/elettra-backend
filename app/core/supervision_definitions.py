"""Version-one storage vocabulary; not public account-management permissions."""

from app.core.password_recovery_definitions import RECOVERY_SECURITY_ACTIONS

LEGACY_AUDIT_ACTIONS = (
    "auth.login_succeeded", "auth.logout", "auth.login_failed",
    "auth.captcha_rejected", "auth.captcha_unavailable", "auth.rate_limited",
    "auth.authorization_denied", "auth.session_revoked",
    "account.created", "account.updated", "account.deleted",
    "account.password_changed", "account.role_changed", "account.agency_changed",
    "work.created", "work.updated", "work.deleted",
    "simulation.submitted", "simulation.started", "simulation.completed",
    "simulation.failed", "supervision.detail_viewed",
)
LEGACY_SECURITY_ACTIONS = (
    "auth.login_failed", "auth.captcha_rejected", "auth.captcha_unavailable",
    "auth.rate_limited", "auth.authorization_denied",
)
VERIFICATION_SECURITY_ACTIONS = ("auth.verification_requested", "auth.verification_rejected")
AUDIT_ACTIONS = LEGACY_AUDIT_ACTIONS + RECOVERY_SECURITY_ACTIONS + VERIFICATION_SECURITY_ACTIONS
SECURITY_ACTIONS = LEGACY_SECURITY_ACTIONS + RECOVERY_SECURITY_ACTIONS + VERIFICATION_SECURITY_ACTIONS
STORED_ROLES = ("admin", "analyst", "viewer", "supervisor")
SESSION_END_REASONS = (
    "logout", "password_changed", "identity_changed", "role_changed",
    "agency_changed", "account_deleted", "operator_revoked",
)
WORK_CONTEXT_CHECK = (
    "(agency_id_at_creation IS NULL AND agency_name_at_creation IS NULL) OR "
    "(agency_id_at_creation IS NOT NULL AND agency_name_at_creation IS NOT NULL "
    "AND char_length(btrim(agency_name_at_creation)) > 0)"
)

# Expansion permits already-affiliated supervisors until the coordinated cutover.
USER_AGENCY_CHECK = "role = 'supervisor' OR company_id IS NOT NULL"
SESSION_AGENCY_CHECK = (
    "((role_at_login IS NULL OR role_at_login = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text])) "
    "AND agency_id_at_login IS NOT NULL AND agency_name_at_login IS NOT NULL) OR "
    "(role_at_login IS NOT NULL AND role_at_login = 'supervisor' "
    "AND agency_id_at_login IS NULL AND agency_name_at_login IS NULL)"
)
PROVENANCE_RESOURCE_KINDS = (
    'prediction', 'optimization', 'analysis', 'bus-models', 'buses', 'depots',
    'shifts', 'auxiliary-trips', 'gtfs-routes',
)
PROVENANCE_BASIS = 'owner_affiliation_before_global_scope'

# Checked against the installed trigger functions, not just their names.
GUARD_FUNCTION_BODIES = {
    'reject_agency_provenance_change': """
BEGIN
    RAISE EXCEPTION 'Agency provenance is immutable' USING ERRCODE = '23514';
END;
""",
    'guard_run_audit_operation': """
BEGIN
    IF NEW.audit_operation_id IS DISTINCT FROM OLD.audit_operation_id THEN
        RAISE EXCEPTION 'Simulation audit operation is immutable, including legacy unknown context' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
""",
    'reject_audit_event_update': """
BEGIN
    RAISE EXCEPTION 'Audit events are immutable' USING ERRCODE = '23514';
END;
""",
    'guard_auth_session_update': """
BEGIN
    IF ROW(NEW.id, NEW.user_id, NEW.agency_id_at_login, NEW.agency_name_at_login, NEW.role_at_login, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.agency_id_at_login, OLD.agency_name_at_login, OLD.role_at_login, OLD.created_at, OLD.expires_at)
       OR NEW.last_seen_at < OLD.last_seen_at
       OR (OLD.ended_at IS NOT NULL AND ROW(NEW.ended_at, NEW.end_reason) IS DISTINCT FROM ROW(OLD.ended_at, OLD.end_reason)) THEN
        RAISE EXCEPTION 'Session identity, expiry and revocation are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
""",
    'guard_supervision_state_update': """
BEGIN
    IF ROW(NEW.id, NEW.schema_version, NEW.installed_at) IS DISTINCT FROM ROW(OLD.id, OLD.schema_version, OLD.installed_at)
       OR (OLD.activated_at IS NOT NULL AND NEW.activated_at IS DISTINCT FROM OLD.activated_at) THEN
        RAISE EXCEPTION 'Supervision installation and activation history are immutable' USING ERRCODE = '23514';
    END IF;
    IF (OLD.activity_history_from IS NOT NULL AND (NEW.activity_history_from IS NULL OR NEW.activity_history_from < OLD.activity_history_from))
       OR (OLD.security_history_from IS NOT NULL AND (NEW.security_history_from IS NULL OR NEW.security_history_from < OLD.security_history_from))
       OR (OLD.sessions_history_from IS NOT NULL AND (NEW.sessions_history_from IS NULL OR NEW.sessions_history_from < OLD.sessions_history_from)) THEN
        RAISE EXCEPTION 'Supervision coverage floors cannot move backwards' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
""",
    'guard_work_agency_context': """
BEGIN
    IF ROW(NEW.agency_id_at_creation, NEW.agency_name_at_creation)
       IS DISTINCT FROM ROW(OLD.agency_id_at_creation, OLD.agency_name_at_creation) THEN
        RAISE EXCEPTION 'Work agency context is immutable, including legacy unknown context' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
""",
}


def sql_text_array(values: tuple[str, ...]) -> str:
    """Render only the static, source-controlled vocabulary above."""
    return "ARRAY[" + ", ".join("'" + value + "'::text" for value in values) + "]"
