"""Operator-only, transactional supervisor role transitions; no HTTP entry point."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, select, text, update

from app.core.supervision_definitions import STORED_ROLES
from app.core.supervision_schema import validate_supervision_storage
from app.models import AuditEvents, AuthSessions, GtfsAgencies, SupervisionState, Users


class ProvisioningError(ValueError):
    pass


@dataclass(frozen=True)
class RoleChangeResult:
    user_id: UUID
    previous_role: str
    role: str
    changed: bool
    revoked_sessions: int
    operation_id: UUID | None


_OPERATOR = text("""
SELECT current_user AS identity,
  pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid='public.users'::regclass), 'MEMBER')
  AND pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid='public.audit_events'::regclass), 'MEMBER')
  AND pg_has_role(session_user, (SELECT relowner FROM pg_class WHERE oid='public.users'::regclass), 'MEMBER')
  AND pg_has_role(session_user, (SELECT relowner FROM pg_class WHERE oid='public.audit_events'::regclass), 'MEMBER') AS allowed
""")


async def set_supervisor_role(session_factory, *, user_id: UUID, role: str, reason: str) -> RoleChangeResult:
    if not isinstance(user_id, UUID) or role not in STORED_ROLES:
        raise ProvisioningError('Specify an exact user UUID and a supported role.')
    reason = reason.strip()
    if not 1 <= len(reason) <= 300 or any(ord(c) < 32 or ord(c) == 127 for c in reason):
        raise ProvisioningError('The audit reason must contain 1–300 printable characters.')
    async with session_factory() as session, session.begin():
        operator = (await session.execute(_OPERATOR)).one()
        if not operator.allowed:
            raise ProvisioningError('Supervisor provisioning requires the migration owner, not application credentials.')
        await validate_supervision_storage(session)
        # Activation is installed only with session-bound login in step 4.
        # This prevents old sub-only tokens from acquiring global visibility.
        state = (await session.execute(select(SupervisionState).with_for_update())).scalar_one()
        if state.activated_at is None:
            raise ProvisioningError('Provisioning requires activated session-bound authentication (step 4).')
        user = (await session.execute(select(Users).where(Users.id == user_id)
                                      .with_for_update())).scalar_one_or_none()
        if user is None:
            raise ProvisioningError('Target user not found.')
        if user.role == role:
            return RoleChangeResult(user.id, user.role, role, False, 0, None)
        if 'supervisor' not in {user.role, role}:
            raise ProvisioningError('This command only grants or removes the supervisor role.')
        agency = await session.get(GtfsAgencies, user.company_id)
        if agency is None:
            raise ProvisioningError('Target user must retain a valid agency affiliation.')
        operation_id = uuid4()
        previous_role = user.role
        user.role = role
        revoked = list((await session.scalars(update(AuthSessions).where(
            AuthSessions.user_id == user.id, AuthSessions.ended_at.is_(None),
        ).values(ended_at=func.clock_timestamp(), end_reason='role_changed').returning(AuthSessions.id))).all())
        context = dict(actor_kind='system', category='activity', outcome='succeeded',
                       owner_user_id=user.id, resource_agency_id=agency.id,
                       resource_agency_name=agency.agency_name[:500], operation_id=operation_id,
                       reason_code='operator_role_change')
        session.add(AuditEvents(
            **context, action='account.role_changed', resource_type='user', resource_id=user.id,
            deduplication_key=f'operator-role:{operation_id}',
            event_metadata={'previous_role': previous_role, 'role': role, 'reason': reason,
                            'operator_db_role': operator.identity, 'revoked_sessions': len(revoked)},
        ))
        for sid in revoked:
            session.add(AuditEvents(**context, action='auth.session_revoked',
                                    resource_type='auth_session', resource_id=sid,
                                    deduplication_key=f'operator-role:{operation_id}:{sid}'))
        await session.flush()
        return RoleChangeResult(user.id, previous_role, role, True, len(revoked), operation_id)


async def activate_session_auth(session_factory):
    """One-way deployment cutover, after all old backend workers are stopped."""
    async with session_factory() as session, session.begin():
        operator = (await session.execute(_OPERATOR)).one()
        if not operator.allowed:
            raise ProvisioningError('Activation requires the migration owner.')
        await validate_supervision_storage(session)
        state = (await session.execute(select(SupervisionState).with_for_update())).scalar_one()
        if state.activated_at is None:
            state.activated_at = await session.scalar(select(func.clock_timestamp()))
            await session.flush()
        return state.activated_at
