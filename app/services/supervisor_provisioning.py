"""Operator-only global identities; transactions never rewrite saved work/history."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from passlib.context import CryptContext
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import exists, func, literal, select, text, update
from sqlalchemy.dialects.postgresql import insert

from app.core.supervision_definitions import STORED_ROLES
from app.core.supervision_schema import validate_supervision_storage
from app.models import (
    AuditEvents, AuthSessions, GtfsAgencies, SupervisionAgencyProvenance,
    SupervisionState, Users,
)
from app.schemas.auth import validate_password_breach, validate_password_strength
from app.services.supervision_context import WORK_MODELS, work_context


class ProvisioningError(ValueError):
    pass


@dataclass(frozen=True)
class RoleChangeResult:
    user_id: UUID
    previous_role: str | None
    role: str
    changed: bool
    revoked_sessions: int
    operation_id: UUID | None
    previous_agency_id: UUID | None
    agency_id: UUID | None
    preserved_resources: int = 0


_OPERATOR = text("""
SELECT current_user AS identity,
  pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid='public.users'::regclass), 'MEMBER')
  AND pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid='public.audit_events'::regclass), 'MEMBER')
  AND pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid='public.supervision_agency_provenance'::regclass), 'MEMBER')
  AND pg_has_role(session_user, (SELECT relowner FROM pg_class WHERE oid='public.users'::regclass), 'MEMBER')
  AND pg_has_role(session_user, (SELECT relowner FROM pg_class WHERE oid='public.audit_events'::regclass), 'MEMBER')
  AND pg_has_role(session_user, (SELECT relowner FROM pg_class WHERE oid='public.supervision_agency_provenance'::regclass), 'MEMBER') AS allowed
""")


def _reason(value):
    value = value.strip() if isinstance(value, str) else ''
    if not 1 <= len(value) <= 300 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ProvisioningError('The audit reason must contain 1–300 printable characters.')
    return value


async def _operator(session):
    await session.execute(text("SET LOCAL lock_timeout='5s'"))
    await session.execute(text("SET LOCAL statement_timeout='60s'"))
    operator = (await session.execute(_OPERATOR)).one()
    if not operator.allowed:
        raise ProvisioningError('Supervisor provisioning requires the migration owner, not application credentials.')
    await validate_supervision_storage(session)
    state = (await session.execute(select(SupervisionState).with_for_update())).scalar_one()
    if state.activated_at is None:
        raise ProvisioningError('Provisioning requires activated session-bound authentication (step 4).')
    # Acquire the table lock BEFORE any target row lock. Profile/login operations
    # lock user rows too: reversing this order can deadlock with their UPDATE.
    # Ordinary SELECTs remain available; concurrent user mutations wait briefly.
    await session.execute(text('LOCK TABLE public.users IN EXCLUSIVE MODE'))
    return operator


async def _preserve_attribution(session, user_id, operation_id):
    # Run only during a maintenance window with all application/job writers
    # drained. Locks also wait for already-writing transactions, and prevent
    # context evidence changing between inventory and detachment. They do not
    # substitute for draining requests/jobs which have not yet started writing.
    await session.execute(text('LOCK TABLE public.gtfs_agencies, public.buses_models, public.buses, '
        'public.depots, public.shifts, public.shifts_structures, public.gtfs_routes, '
        'public.gtfs_trips, public.elevation_profile_jobs, public.prediction_runs, '
        'public.optimization_runs, public.yearly_analysis IN SHARE MODE'))
    table = SupervisionAgencyProvenance.__table__
    count = 0
    for kind in WORK_MODELS:
        ctx = work_context(kind, include_provenance=False)
        # Removing one agency from conflicting evidence could falsely turn an
        # unknown context into a consistent one. This table stores consistent
        # provenance only: refuse that conversion instead of guessing/backfilling.
        ambiguous = select(ctx.c.id).where(ctx.c.owner_user_id == user_id,
            ctx.c.agency_context_source == 'unknown', ctx.c.agency_conflict,
            ~exists(select(1).where(SupervisionAgencyProvenance.resource_kind == kind,
                SupervisionAgencyProvenance.resource_id == ctx.c.id,
                SupervisionAgencyProvenance.owner_user_id == user_id))).limit(1)
        if await session.scalar(ambiguous) is not None:
            raise ProvisioningError('Ambiguous legacy agency evidence prevents conversion; no changes were applied.')
        candidates = select(literal(kind), ctx.c.id, ctx.c.owner_user_id,
                            ctx.c.agency_id, ctx.c.agency_name, literal(operation_id)).where(
            ctx.c.owner_user_id == user_id, ctx.c.agency_context_source == 'derived_current',
        )
        # Never invent a name or silently skip a context whose verified label is
        # missing: losing attribution must abort the entire conversion.
        invalid = select(ctx.c.id).where(ctx.c.owner_user_id == user_id,
            ctx.c.agency_context_source == 'derived_current',
            (ctx.c.agency_name.is_(None)) | (func.length(func.btrim(ctx.c.agency_name)) == 0)).limit(1)
        if await session.scalar(invalid) is not None:
            raise ProvisioningError('Legacy work has an unavailable agency label; conversion was not applied.')
        # Existing provenance always wins, including after a demotion/re-promotion.
        # No UPDATE, snapshot backfill or business-row mutation is performed.
        statement = insert(table).from_select(
            ['resource_kind', 'resource_id', 'owner_user_id', 'agency_id', 'agency_name', 'operation_id'],
            candidates).on_conflict_do_nothing(index_elements=['resource_kind', 'resource_id'])
        result = await session.execute(statement)
        count += result.rowcount
    return count


async def set_supervisor_role(session_factory, *, user_id: UUID, role: str, reason: str,
                              agency_id: UUID | None = None) -> RoleChangeResult:
    if not isinstance(user_id, UUID) or role not in STORED_ROLES:
        raise ProvisioningError('Specify an exact user UUID and a supported role.')
    reason = _reason(reason)
    if role == 'supervisor' and agency_id is not None:
        raise ProvisioningError('A global supervisor cannot have an agency.')
    if agency_id is not None and not isinstance(agency_id, UUID):
        raise ProvisioningError('Specify an exact destination agency UUID.')
    async with session_factory() as session, session.begin():
        operator = await _operator(session)
        user = (await session.execute(select(Users).where(Users.id == user_id)
                                      .with_for_update())).scalar_one_or_none()
        if user is None:
            raise ProvisioningError('Target user not found.')
        previous_role, previous_agency_id = user.role, user.company_id
        if user.role not in STORED_ROLES or (user.role != 'supervisor' and user.company_id is None):
            raise ProvisioningError('The existing identity has an invalid role/agency context.')
        if user.role == role == 'supervisor' and user.company_id is None:
            return RoleChangeResult(user.id, user.role, role, False, 0, None, None, None)
        if 'supervisor' not in {user.role, role}:
            raise ProvisioningError('This command only grants or removes the supervisor role.')
        previous_agency = await session.get(GtfsAgencies, user.company_id) if user.company_id else None
        if user.company_id is not None and (previous_agency is None or not previous_agency.agency_name.strip()):
            raise ProvisioningError('The previous agency must have a valid historical label.')
        destination = None
        if role != 'supervisor':
            if agency_id is None:
                raise ProvisioningError('Demotion requires an explicitly selected existing agency UUID.')
            destination = await session.get(GtfsAgencies, agency_id)
            if destination is None or not destination.agency_name.strip():
                raise ProvisioningError('The destination agency must exist and have a valid label.')
        operation_id = uuid4()
        preserved = await _preserve_attribution(session, user.id, operation_id) if previous_agency else 0
        user.role, user.company_id = role, destination.id if destination else None
        revoked = (await session.execute(update(AuthSessions).where(
            AuthSessions.user_id == user.id, AuthSessions.ended_at.is_(None),
        ).values(ended_at=func.clock_timestamp(), end_reason='role_changed' if previous_role != role else 'agency_changed')
            .returning(AuthSessions.id, AuthSessions.agency_id_at_login, AuthSessions.agency_name_at_login))).all()
        context = dict(actor_kind='system', category='activity', outcome='succeeded',
                       owner_user_id=user.id, operation_id=operation_id, reason_code='operator_role_change')
        action = 'account.role_changed' if previous_role != role else 'account.agency_changed'
        session.add(AuditEvents(
            **context, action=action, resource_type='user', resource_id=user.id,
            resource_agency_id=user.company_id,
            resource_agency_name=destination.agency_name[:500] if destination else None,
            deduplication_key=f'operator-role:{operation_id}',
            event_metadata={'previous_role': previous_role, 'role': role, 'reason': reason,
                            'previous_agency_id': str(previous_agency_id) if previous_agency_id else None,
                            'previous_agency_name': previous_agency.agency_name[:500] if previous_agency else None,
                            'agency_id': str(user.company_id) if user.company_id else None,
                            'agency_name': destination.agency_name[:500] if destination else None,
                            'operator_db_role': operator.identity, 'revoked_sessions': len(revoked),
                            'preserved_resources': preserved},
        ))
        for sid, snapshot_id, snapshot_name in revoked:
            session.add(AuditEvents(**context, action='auth.session_revoked',
                                    resource_type='auth_session', resource_id=sid,
                                    resource_agency_id=snapshot_id, resource_agency_name=snapshot_name,
                                    deduplication_key=f'operator-role:{operation_id}:{sid}'))
        await session.flush()
        return RoleChangeResult(user.id, previous_role, role, True, len(revoked), operation_id,
                                previous_agency_id, user.company_id, preserved)


async def create_supervisor(session_factory, *, email: str, full_name: str, password: str,
                            reason: str) -> RoleChangeResult:
    """Explicit creation only: existing accounts are never reset or overwritten."""
    from app.services.account_identity import lock_email, matching_account_ids
    reason = _reason(reason)
    try:
        email = str(TypeAdapter(EmailStr).validate_python(email)).strip().casefold()
        if not isinstance(full_name, str) or not 1 <= len(full_name.strip()) <= 200:
            raise ValueError()
        full_name = full_name.strip()
        if not isinstance(password, str) or len(password.encode('utf-8')) > 72:
            raise ValueError()
        validate_password_strength(password)
        await validate_password_breach(password)
    except (ValueError, ValidationError):
        raise ProvisioningError('Invalid identity or password; use a valid email, name (1–200 characters) and a strong password (maximum 72 UTF-8 bytes).') from None
    # No application settings/engine import, and no plaintext/hash in the result
    # or audit. Hash outside the bounded database transaction.
    password_hash = CryptContext(schemes=['bcrypt'], deprecated='auto').hash(password)
    async with session_factory() as session, session.begin():
        operator = await _operator(session)
        await lock_email(session, email)
        if await matching_account_ids(session, email):
            raise ProvisioningError('An account with this email already exists; specify its UUID for an explicit transition.')
        user = Users(id=uuid4(), email=email, full_name=full_name, password_hash=password_hash,
                     role='supervisor', company_id=None)
        operation_id = uuid4()
        session.add(user)
        await session.flush()
        if await session.scalar(text("SELECT to_regclass('public.email_verification_accounts') IS NOT NULL")):
            await session.execute(text("""INSERT INTO public.email_verification_accounts(user_id,email,state)
                VALUES (:id,:email,'operator_exempt')"""), {'id': user.id, 'email': user.email})
        session.add(AuditEvents(actor_kind='system', category='activity', outcome='succeeded',
            owner_user_id=user.id, action='account.created', resource_type='user', resource_id=user.id,
            operation_id=operation_id, reason_code='operator_supervisor_creation',
            deduplication_key=f'operator-create:{operation_id}',
            event_metadata={'role': 'supervisor', 'reason': reason, 'operator_db_role': operator.identity}))
        await session.flush()
        return RoleChangeResult(user.id, None, 'supervisor', True, 0, operation_id, None, None)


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
