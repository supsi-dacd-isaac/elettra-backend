"""Transaction-bound work history for the application's session factory.

Only ORM business writes are collected. Flushes do not publish history: the
outer commit writes the collected events on the same connection. Workers use
the same factory, but lifecycle events always identify the system as actor.
"""

from copy import deepcopy
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import event, func, inspect, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.identity_agency import IdentityAgencyError, verified_identity_agency

from app.models import (
    AuditEvents, Buses, BusesModels, Depots, GtfsAgencies, GtfsRoutes,
    GtfsStops, GtfsTrips, OptimizationRuns, PredictionRuns, Shifts,
    ShiftsStructures, Users, YearlyAnalysis,
)


RUNS = (PredictionRuns, OptimizationRuns)
TYPES = {BusesModels: 'bus_model', Buses: 'bus', Depots: 'depot',
         Shifts: 'shift', YearlyAnalysis: 'yearly_analysis', GtfsRoutes: 'gtfs_route',
         GtfsTrips: 'gtfs_trip', GtfsStops: 'gtfs_stop',
         PredictionRuns: 'prediction_run', OptimizationRuns: 'optimization_run'}
TERMINAL = {'completed', 'failed'}
FAILURE_REASONS = {'calculation_failed', 'worker_failed', 'api_restart'}


@dataclass(frozen=True)
class WorkActor:
    user_id: UUID
    role: str
    agency_id: UUID | None
    agency_name: str | None
    session_id: UUID | None
    request_id: UUID
    operation_id: UUID


class WorkAuditSession(Session):
    """Opt-in session; seed/import scripts and unrelated sessions stay explicit."""


class WorkAuditAsyncSession(AsyncSession):
    async def commit(self):
        try:
            await super().commit()
        except HTTPException:
            await self.rollback()
            raise


async def record_work_change(db, obj, fields):
    """Include a logical parent when a bulk child write does not dirty it."""
    if db.info.get('work_actor') or db.info.get('audit_system_work'):
        await db.run_sync(lambda session: _work(session, obj, 'work.updated', fields))


def bind_system_work(db, operation_id=None):
    """Explicit operator maintenance, without attributing it to a login."""
    db.info['audit_system_work'] = True
    db.info['audit_operation_id'] = operation_id or uuid4()
    return db.info['audit_operation_id']


async def bind_work_actor(db, request, user):
    from app.services.security_audit import request_id
    try:
        agency_id, name = await verified_identity_agency(db, user)
    except SQLAlchemyError:
        await db.rollback()
        _storage_failure()
    except IdentityAgencyError:
        raise HTTPException(503, 'Work audit agency is unavailable.') from None
    rid = request_id(request)
    db.info['work_actor'] = WorkActor(user.id, user.role, agency_id, name,
                                     getattr(request.state, 'auth_session_id', None), rid, rid)


def _agency(session, owner):
    if owner is None:
        return None, None
    actor = session.info.get('work_actor')
    if actor and owner == actor.user_id:
        return actor.agency_id, actor.agency_name
    workspace = session.info.get('personal_workspace')
    if workspace and owner == workspace.owner_id:
        name = session.scalar(select(GtfsAgencies.agency_name).where(GtfsAgencies.id == workspace.agency_id))
        return workspace.agency_id, name[:500] if name else None
    row = session.execute(select(Users.company_id, GtfsAgencies.agency_name).join(
        GtfsAgencies, GtfsAgencies.id == Users.company_id).where(Users.id == owner)).first()
    return (row[0], row[1][:500]) if row else (None, None)


def _owner(session, obj):
    if isinstance(obj, YearlyAnalysis):
        marker = (obj.features or {}).get('_owner_user_id')
        if marker is None and obj.optimization_run_id:
            return session.scalar(select(OptimizationRuns.user_id).where(OptimizationRuns.id == obj.optimization_run_id))
        try:
            return UUID(marker) if marker else None
        except (ValueError, TypeError, AttributeError):
            return None
    if isinstance(obj, Shifts):
        for bus in session.new:
            if isinstance(bus, Buses) and bus.id == obj.bus_id:
                return bus.user_id
        return session.scalar(select(Buses.user_id).where(Buses.id == obj.bus_id))
    if isinstance(obj, GtfsTrips):
        actor = session.info.get('work_actor')
        return actor.user_id if actor and (obj.status or 'gtfs') != 'gtfs' else None
    return getattr(obj, 'user_id', None)


def _context(session, obj):
    owner = _owner(session, obj)
    if isinstance(obj, (*RUNS, YearlyAnalysis)):
        # A null historical snapshot remains unknown, even after owner transfer.
        return owner, obj.agency_id_at_creation, obj.agency_name_at_creation
    if isinstance(obj, GtfsRoutes):
        name = session.scalar(select(GtfsAgencies.agency_name).where(GtfsAgencies.id == obj.agency_id))
        return None, obj.agency_id, name[:500] if name else None
    if isinstance(obj, GtfsTrips):
        row = session.execute(select(GtfsRoutes.agency_id, GtfsAgencies.agency_name).join(
            GtfsAgencies, GtfsAgencies.id == GtfsRoutes.agency_id).where(GtfsRoutes.id == obj.route_id)).first()
        return owner, row[0] if row else None, row[1][:500] if row else None
    if owner:
        return owner, *_agency(session, owner)
    actor = session.info.get('work_actor')
    return None, actor.agency_id if actor else None, actor.agency_name if actor else None


def _base(session, obj, action, *, system=False):
    actor = session.info.get('work_actor') if not system else None
    owner, agency, name = _context(session, obj)
    return dict(category='activity', action=action,
                outcome='failed' if action == 'simulation.failed' else 'succeeded',
                actor_kind='user' if actor else 'system',
                actor_user_id=actor.user_id if actor else None, actor_role=actor.role if actor else None,
                actor_agency_id=actor.agency_id if actor else None,
                actor_agency_name=actor.agency_name if actor else None,
                owner_user_id=owner, resource_agency_id=agency, resource_agency_name=name,
                resource_type='auxiliary_trip' if isinstance(obj, GtfsTrips) and (obj.status or 'gtfs') != 'gtfs' else TYPES[type(obj)],
                resource_id=obj.id, session_id=actor.session_id if actor else None,
                request_id=actor.request_id if actor else None,
                operation_id=getattr(obj, 'audit_operation_id', None) or (
                    actor.operation_id if actor else session.info.get('audit_operation_id')))


def _work(session, obj, action, fields=()):
    allowed = set(inspect(obj).mapper.column_attrs.keys()) | {'location', 'structures'}
    if set(fields) - allowed:
        raise ValueError('Unsupported work audit field')
    buffer = session.info.setdefault('work_events', {})
    key = ('work', type(obj).__name__, obj.id)
    old = buffer.get(key)
    if old and old['action'] == 'work.created':
        if action == 'work.deleted':
            buffer.pop(key)
            return
        action = 'work.created'
    fields = set(fields) | set(old['metadata'].get('changed_fields', []) if old else [])
    row = _base(session, obj, action)
    # Names only, from mapped columns; never values from specs/programmes/results.
    row['metadata'] = {'changed_fields': sorted(fields)} if action != 'work.deleted' else {}
    row['deduplication_key'] = old['deduplication_key'] if old else f'work:{uuid4()}:{obj.id}'
    buffer[key] = row


def _snapshot_new(session, obj):
    parent = session.info.get('audit_parent_run')
    if isinstance(obj, PredictionRuns) and obj.yearly_analysis_id:
        parent = session.get(YearlyAnalysis, obj.yearly_analysis_id)
    if isinstance(obj, YearlyAnalysis) and obj.optimization_run_id:
        parent = session.get(OptimizationRuns, obj.optimization_run_id)
    if parent is not None and parent.agency_id_at_creation is not None:
        agency, name = parent.agency_id_at_creation, parent.agency_name_at_creation
    else:
        agency, name = _agency(session, _owner(session, obj))
    obj.agency_id_at_creation, obj.agency_name_at_creation = agency, name
    if isinstance(obj, RUNS):
        actor = session.info.get('work_actor')
        obj.audit_operation_id = obj.audit_operation_id or session.info.get('audit_operation_id') or (
            getattr(parent, 'audit_operation_id', None) if parent is not None else None) or (
            actor.operation_id if actor else uuid4())


@event.listens_for(WorkAuditSession, 'before_flush')
def collect_work(session, flush_context, instances):
    try:
        _collect_work(session)
    except SQLAlchemyError:
        _storage_failure()


def _collect_work(session):
    actor = session.info.get('work_actor')
    track_work = actor is not None or session.info.get('audit_system_work', False)
    # Resolve defaults before recording IDs; all events must target real UUIDs.
    new = list(session.new)
    for obj in new:
        if type(obj) in TYPES and obj.id is None:
            obj.id = uuid4()
    for obj in new:
        if isinstance(obj, (*RUNS, YearlyAnalysis)):
            _snapshot_new(session, obj)
        if isinstance(obj, RUNS):
            if track_work:
                operation = obj.audit_operation_id
                buffer = session.info.setdefault('work_events', {})
                key = ('submission', operation)
                if key not in buffer:
                    row = _base(session, obj, 'simulation.submitted')
                    row.update(resource_type='simulation_operation', resource_id=operation,
                               metadata={'run_count': 0, 'runs': []},
                               deduplication_key=f'submission:{operation}')
                    buffer[key] = row
                metadata = buffer[key]['metadata']
                metadata['run_count'] += 1
                if len(metadata['runs']) < 64:
                    metadata['runs'].append({'id': str(obj.id), 'type': TYPES[type(obj)]})
            continue
        if track_work and type(obj) in TYPES:
            _work(session, obj, 'work.created', inspect(obj).mapper.column_attrs.keys())

    for obj in list(session.dirty):
        if type(obj) not in TYPES or obj in session.deleted:
            continue
        state = inspect(obj)
        fields = {a.key for a in state.mapper.column_attrs if state.attrs[a.key].history.has_changes()}
        if isinstance(obj, RUNS):
            if 'status' in fields:
                old = session.scalar(select(type(obj).status).where(type(obj).id == obj.id).with_for_update())
                if old in TERMINAL and obj.status != old:
                    raise ValueError('A terminal simulation cannot be reopened or overwritten')
                if old != obj.status and obj.status in {'running', *TERMINAL}:
                    now = session.scalar(select(func.clock_timestamp()))
                    if obj.status == 'running' and obj.started_at is None:
                        obj.started_at = now
                    if obj.status in TERMINAL:
                        obj.completed_at = now
                    action = {'running': 'simulation.started', 'completed': 'simulation.completed',
                              'failed': 'simulation.failed'}[obj.status]
                    row = _base(session, obj, action, system=True)
                    row.update(metadata={'status': obj.status}, occurred_at=now,
                               deduplication_key=f'lifecycle:{TYPES[type(obj)]}:{obj.id}:{action}')
                    if obj.status == 'failed':
                        reason = session.info.get('simulation_failure_reason', 'calculation_failed')
                        if reason not in FAILURE_REASONS:
                            raise ValueError('Unsupported simulation failure reason')
                        row['reason_code'] = reason
                    session.info.setdefault('work_events', {})[('lifecycle', obj.id, action)] = row
            fields &= {'name'}
        if track_work and fields:
            if isinstance(obj, GtfsStops):
                depots = list(session.scalars(select(Depots).where(Depots.stop_id == obj.id)))
                if depots:
                    for depot in depots:
                        _work(session, depot, 'work.updated', {'location'})
                    continue
            _work(session, obj, 'work.updated', fields)
    if track_work:
        deleted_depot_stops = session.info.setdefault('work_depot_stops', set())
        deleted_depot_stops.update(obj.stop_id for obj in session.deleted if isinstance(obj, Depots) and obj.stop_id)
        for obj in list(session.deleted):
            if type(obj) in TYPES and not (
                isinstance(obj, GtfsStops) and obj.id in deleted_depot_stops
            ):
                _work(session, obj, 'work.deleted')
            if isinstance(obj, Shifts):
                # These roots are removed by the database's ON DELETE CASCADE.
                for run in session.scalars(select(PredictionRuns).where(PredictionRuns.shift_id == obj.id)):
                    _work(session, run, 'work.deleted')
        # Legacy shift edits can change only their child rows.
        for obj in [*session.new, *session.dirty, *session.deleted]:
            if isinstance(obj, ShiftsStructures):
                parent = session.get(Shifts, obj.shift_id)
                if parent and parent not in session.deleted:
                    _work(session, parent, 'work.updated', {'structures'})


def _logical_depots(session):
    """Fold internal stop writes into a single logical depot change."""
    buffer = session.info.get('work_events', {})
    for key, row in list(buffer.items()):
        if row['resource_type'] != 'gtfs_stop':
            continue
        depots = list(session.scalars(select(Depots).where(Depots.stop_id == row['resource_id'])))
        if depots:
            buffer.pop(key)
            for depot in depots:
                _work(session, depot, 'work.updated', {'location'})


@event.listens_for(WorkAuditSession, 'before_commit')
def publish_work(session):
    if session.in_nested_transaction():
        return
    session.flush()
    from app.services.security_audit import get_security_audit
    try:
        if session.info.get('work_actor') or session.info.get('audit_system_work'):
            _logical_depots(session)
        rows = list(session.info.get('work_events', {}).values())
        if not rows:
            return
        workspace = session.info.get('personal_workspace')
        for row in rows:
            if workspace:
                row['metadata']['workspace_id'] = str(workspace.id)
            session.execute(insert(AuditEvents.__table__).values(**row).on_conflict_do_nothing(
                index_elements=['deduplication_key']))
    except SQLAlchemyError:
        _storage_failure()
    get_security_audit().note_success()


def _storage_failure():
    from app.services.security_audit import get_security_audit
    get_security_audit().note_failure()
    raise HTTPException(503, 'Work audit storage is temporarily unavailable.') from None


@event.listens_for(WorkAuditSession, 'after_transaction_create')
def savepoint_created(session, transaction):
    if transaction.nested:
        session.info.setdefault('work_savepoints', {})[transaction] = deepcopy((
            session.info.get('work_events', {}), session.info.get('work_depot_stops', set())))


@event.listens_for(WorkAuditSession, 'after_soft_rollback')
def discard_rolled_back_work(session, previous_transaction):
    if previous_transaction.nested:
        rows, stops = session.info.get('work_savepoints', {}).pop(previous_transaction, ({}, set()))
        session.info['work_events'], session.info['work_depot_stops'] = rows, stops
    elif previous_transaction.parent is None:
        session.info.pop('work_events', None)
        session.info.pop('work_savepoints', None)
        session.info.pop('work_depot_stops', None)


@event.listens_for(WorkAuditSession, 'after_commit')
def discard_committed_work(session):
    if not session.in_nested_transaction():
        session.info.pop('work_events', None)
        session.info.pop('work_savepoints', None)
        session.info.pop('work_depot_stops', None)
