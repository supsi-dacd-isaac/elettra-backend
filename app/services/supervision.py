"""Read-only SQL supervision. No ordinary business handler is called here."""

import asyncio
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select, text, union_all
from sqlalchemy.exc import SQLAlchemyError

from app.core.supervision_definitions import AUDIT_ACTIONS
from app.core.workspaces import workspace_mode
from app.models import AuditEvents, AuthSessions, GtfsAgencies, GtfsTrips, PersonalWorkspaces, SupervisionState, Users
from app.schemas.supervision import (
    AgencyDistribution, AgencyListItem, Coverage, EventSummary, Overview,
    SessionSummary, SupervisionMeta, SupervisionPage, UserSummary, WorkSummary,
)
from app.services.supervision_context import WORK_MODELS, context_for_ids, direct_work_agencies, work_context
from app.services.supervision_runs import CONTEXT_BATCH_SIZE, run_page, run_status_counts
from app.services.supervision_privacy import event_metadata
from app.services.supervision_labels import enrich_labels


def unavailable():
    return HTTPException(503, detail={'code': 'supervision_unavailable', 'message': 'Supervision is temporarily unavailable.'})


def not_found():
    return HTTPException(404, detail={'code': 'supervision_not_found', 'message': 'Saved record not found.'})


def invalid(message):
    raise HTTPException(422, detail=message)


class SupervisionReader:
    def __init__(self, db, sessions, actor, audit, policy, *, endpoint_templates=()):
        self.db, self.sessions, self.actor, self.audit, self.policy = db, sessions, actor, audit, policy
        self.endpoint_templates = frozenset(endpoint_templates)

    async def initialize(self):
        self.now = await self.db.scalar(select(func.transaction_timestamp()))
        state = await self.db.get(SupervisionState, True)
        if state is None:
            raise unavailable()
        self.enabled_at = state.activated_at
        self.history_floors = {kind: getattr(state, kind + '_history_from', None) for kind in ('activity', 'security', 'sessions')}
        self.activity_cutoff = self.now - timedelta(days=self.policy.activity_retention_days)
        self.security_cutoff = self.now - timedelta(days=self.policy.security_retention_days)
        self.session_cutoff = self.now - timedelta(days=self.policy.ended_session_retention_days)

    def window(self, filters, *, default=False, dated=True):
        start, end = filters.from_, filters.to
        if not dated and (start is not None or end is not None):
            invalid('This resource has no recorded creation timestamp; date filters are unsupported.')
        if start is None and end is None and not default:
            return None, None
        end = end or self.now
        start = start or end - timedelta(days=30)
        if start >= end or end - start > timedelta(days=366):
            invalid('The window must be increasing and at most 366 days.')
        return start, end

    @staticmethod
    def dates(query, column, window):
        start, end = window
        if start is not None:
            query = query.where(column >= start, column < end)
        return query

    def meta(self, sources, window=(None, None)):
        def guaranteed(cutoff, kind):
            floor = self.history_floors[kind]
            return max(self.enabled_at, cutoff, floor or cutoff) if self.enabled_at else None
        cuts = {'logins': guaranteed(self.activity_cutoff, 'activity'), 'submissions': guaranteed(self.activity_cutoff, 'activity'),
                'security_rejections': guaranteed(self.security_cutoff, 'security'), 'sessions': guaranteed(self.session_cutoff, 'sessions'),
                'saved_work': None}
        start, end = window
        coverage = {}
        for source in sources:
            current = source == 'saved_work'
            complete = current or bool(start is not None and cuts[source] is not None and start >= cuts[source] and end <= self.now)
            coverage[source] = Coverage(available_from=cuts[source], available_until=self.now, complete=complete,
                                        current_records_only=current, sampled=source == 'security_rejections')
        return SupervisionMeta(generated_at=self.now, audit_enabled_at=self.enabled_at,
                               activity_retained_from=guaranteed(self.activity_cutoff, 'activity'), security_retained_from=guaranteed(self.security_cutoff, 'security'),
                               sessions_retained_from=guaranteed(self.session_cutoff, 'sessions'),
                               coverage_complete_for_requested_window=all(c.complete for c in coverage.values()), coverage=coverage)

    def retained_events(self):
        return or_(and_(AuditEvents.category == 'activity', AuditEvents.occurred_at >= self.activity_cutoff),
                   and_(AuditEvents.category == 'security', AuditEvents.occurred_at >= self.security_cutoff))

    def valid_sessions(self):
        return and_(AuthSessions.ended_at.is_(None), AuthSessions.expires_at > self.now)

    def retained_sessions(self):
        return or_(self.valid_sessions(), func.least(AuthSessions.ended_at, AuthSessions.expires_at) >= self.session_cutoff)

    async def page(self, query, filters, order, mapper, sources, window):
        total = await self.db.scalar(select(func.count()).select_from(query.subquery()))
        rows = (await self.db.execute(query.order_by(*order).offset(filters.skip).limit(filters.limit))).mappings().all()
        return await self.page_response(rows, total, filters, mapper, sources, window)

    async def page_response(self, rows, total, filters, mapper, sources, window):
        items = [mapper(row) for row in rows]
        if items and isinstance(items[0], (SessionSummary, EventSummary, WorkSummary)):
            await enrich_labels(self.db, items)
        return SupervisionPage(items=items, total=total, skip=filters.skip, limit=filters.limit, count=len(items),
                               has_previous=filters.skip > 0, has_next=filters.skip + len(items) < total,
                               meta=self.meta(sources, window))

    @staticmethod
    def search(query, filters, *columns):
        if filters.q is not None:
            literal_q = filters.q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            query = query.where(or_(*(column.ilike('%' + literal_q + '%', escape='\\') for column in columns)))
        return query

    def users_query(self):
        logins = select(AuditEvents.owner_user_id.label('uid'), func.max(AuditEvents.occurred_at).label('last_successful_login_at')).where(
            AuditEvents.action == 'auth.login_succeeded', self.retained_events()).group_by(AuditEvents.owner_user_id).subquery()
        sessions = select(AuthSessions.user_id.label('uid'), func.max(AuthSessions.last_seen_at).label('last_seen_at'),
                          func.count().filter(self.valid_sessions()).label('valid_session_count')).where(self.retained_sessions()).group_by(AuthSessions.user_id).subquery()
        return select(Users.id, Users.email, Users.full_name, Users.role, Users.company_id.label('agency_id'),
                      GtfsAgencies.agency_name, Users.created_at, logins.c.last_successful_login_at, sessions.c.last_seen_at,
                      func.coalesce(sessions.c.valid_session_count, 0).label('valid_session_count')).outerjoin(GtfsAgencies, GtfsAgencies.id == Users.company_id).outerjoin(
                          logins, logins.c.uid == Users.id).outerjoin(sessions, sessions.c.uid == Users.id)

    async def users(self, filters):
        window = self.window(filters)
        query = self.dates(self.users_query(), Users.created_at, window)
        if filters.agency_id:
            query = query.where(Users.company_id == filters.agency_id)
        query = self.search(query, filters, Users.email, Users.full_name)
        return await self.page(query, filters, [Users.created_at.desc(), Users.id.desc()], lambda r: UserSummary(**r),
                               ['logins', 'sessions', 'saved_work'], window)

    async def sessions_list(self, filters):
        window = self.window(filters)
        status = case((AuthSessions.ended_at.is_not(None), 'revoked'), (AuthSessions.expires_at <= self.now, 'expired'), else_='valid')
        columns = [getattr(AuthSessions, name) for name in SessionSummary.model_fields if hasattr(AuthSessions, name)]
        query = self.dates(select(*columns, status.label('status')).where(self.retained_sessions()), AuthSessions.created_at, window)
        for name, column in [('user_id', AuthSessions.user_id), ('agency_id', AuthSessions.agency_id_at_login), ('status', status)]:
            if getattr(filters, name) is not None:
                query = query.where(column == getattr(filters, name))
        return await self.page(query, filters, [AuthSessions.created_at.desc(), AuthSessions.id.desc()], lambda r: SessionSummary(**r), ['sessions'], window)

    def event_dto(self, row):
        data = dict(row)
        data['metadata'] = event_metadata(data['action'], data['metadata'], allowed_endpoints=self.endpoint_templates)
        safe_reasons = {'invalid_credentials', 'permission_denied', 'request_quota_exceeded', 'captcha_required', 'captcha_rejected',
                        'captcha_invalid', 'captcha_unavailable', 'calculation_failed', 'api_restart', 'worker_failed',
                        'invalid_verification_link', 'operator_role_change', 'operator_supervisor_creation', 'operator_restore', 'session_auth_activation'}
        if data['reason_code'] not in safe_reasons:
            data['reason_code'] = None
        return EventSummary(**data)

    def events_query(self):
        return select(*(getattr(AuditEvents, name) for name in EventSummary.model_fields if name != 'metadata' and hasattr(AuditEvents, name)),
                      AuditEvents.event_metadata.label('metadata')).where(self.retained_events())

    async def events(self, filters):
        if filters.action is not None and filters.action not in AUDIT_ACTIONS:
            invalid('Unknown audit action.')
        if filters.resource_type is not None and filters.resource_type not in {
            'user', 'auth_session', 'bus_model', 'bus', 'depot', 'shift', 'yearly_analysis', 'gtfs_route', 'gtfs_trip', 'gtfs_stop',
            'auxiliary_trip', 'prediction_run', 'optimization_run', 'simulation_operation', 'audit_event',
        }:
            invalid('Unknown resource type.')
        window = self.window(filters, default=True)
        query = self.dates(self.events_query(), AuditEvents.occurred_at, window)
        for name, column in [('user_id', AuditEvents.owner_user_id), ('actor_user_id', AuditEvents.actor_user_id),
                             ('agency_id', AuditEvents.resource_agency_id), ('actor_agency_id', AuditEvents.actor_agency_id),
                             *((field, getattr(AuditEvents, field)) for field in ('category', 'action', 'resource_type', 'resource_id', 'operation_id'))]:
            if getattr(filters, name) is not None:
                query = query.where(column == getattr(filters, name))
        sources = ['logins', 'submissions'] if filters.category == 'activity' else ['security_rejections'] if filters.category == 'security' else ['logins', 'submissions', 'security_rejections']
        return await self.page(query, filters, [AuditEvents.occurred_at.desc(), AuditEvents.id.desc()], self.event_dto, sources, window)

    @staticmethod
    def work_dto(row):
        data = {key: row[key] for key in WorkSummary.model_fields if key in row}
        warnings = [label for key, label in [('owner_conflict', 'conflicting_owners'), ('agency_conflict', 'conflicting_agency_evidence'),
                                            ('invalid_owner', 'invalid_owner_marker'), ('owner_missing', 'unknown_owner'),
                                            ('provenance_owner_mismatch', 'provenance_owner_mismatch')] if row[key]]
        if row['agency_context_source'] == 'unknown':
            warnings.append('unknown_agency')
        start, end = row['started_at'], row['completed_at']
        if start is not None and end is not None:
            duration = (end - start).total_seconds()
            if duration >= 0:
                data['duration_seconds'] = duration
            else:
                warnings.append('invalid_duration')
        return WorkSummary(**data, integrity_warnings=warnings)

    async def runs(self, filters):
        window = self.window(filters)
        rows, total = await run_page(self.db, filters, window)
        return await self.page_response(rows, total, filters, self.work_dto, ['saved_work'], window)

    async def auxiliary_trips(self, filters, window):
        keys = select(GtfsTrips.id).where(GtfsTrips.status != 'gtfs')
        ordered = keys.order_by(GtfsTrips.id.desc())
        if filters.user_id is None and filters.agency_id is None and filters.agency_context_source is None:
            total = await self.db.scalar(select(func.count()).select_from(keys.subquery()))
            page_ids = (await self.db.scalars(ordered.offset(filters.skip).limit(filters.limit))).all()
        else:
            total, page_ids = 0, []
            cursor = await self.db.stream_scalars(ordered)
            try:
                async for ids in cursor.partitions(CONTEXT_BATCH_SIZE):
                    ctx = context_for_ids('auxiliary-trips', ids)
                    matches = select(ctx.c.id)
                    for column, value in ((ctx.c.owner_user_id, filters.user_id), (ctx.c.agency_id, filters.agency_id),
                                          (ctx.c.agency_context_source, filters.agency_context_source)):
                        if value is not None:
                            matches = matches.where(column == value)
                    matched = (await self.db.scalars(matches.order_by(ctx.c.id.desc()))).all()
                    start = max(0, filters.skip - total)
                    page_ids.extend(matched[start:start + filters.limit - len(page_ids)])
                    total += len(matched)
            finally:
                await cursor.close()
        rows = []
        if page_ids:
            ctx = context_for_ids('auxiliary-trips', page_ids)
            rows = (await self.db.execute(select(ctx).order_by(ctx.c.id.desc()))).mappings().all()
        return await self.page_response(rows, total, filters, self.work_dto, ['saved_work'], window)

    async def works(self, filters, kinds):
        dated = all(hasattr(WORK_MODELS[kind], 'created_at') for kind in kinds)
        window = self.window(filters, dated=dated)
        if kinds == ['auxiliary-trips']:
            return await self.auxiliary_trips(filters, window)
        contexts = [work_context(kind) for kind in kinds]
        source = union_all(*(select(context) for context in contexts)).subquery()
        query = self.dates(select(source), source.c.created_at, window)
        for name, column in [('user_id', source.c.owner_user_id), ('agency_id', source.c.agency_id),
                             ('agency_context_source', source.c.agency_context_source), ('kind', source.c.kind),
                             ('status', source.c.status), ('operation_id', source.c.operation_id)]:
            value = getattr(filters, name, None)
            if value is not None:
                query = query.where(column == value)
        return await self.page(query, filters, [source.c.created_at.desc().nulls_last(), source.c.id.desc(), source.c.kind.desc()],
                               self.work_dto, ['saved_work'], window)

    async def agencies(self, filters):
        window = self.window(filters, dated=False)
        query = select(GtfsAgencies.id, GtfsAgencies.agency_name.label('name'), GtfsAgencies.agency_timezone.label('timezone'),
                       select(func.count()).where(Users.company_id == GtfsAgencies.id).scalar_subquery().label('current_user_count'))
        if filters.agency_id:
            query = query.where(GtfsAgencies.id == filters.agency_id)
        if filters.user_id is not None:
            workspace_agencies = select(PersonalWorkspaces.agency_id).where(PersonalWorkspaces.owner_user_id == filters.user_id)
            # Legacy deployments have no personal workspace directory.
            query = query.where(GtfsAgencies.id.in_(workspace_agencies) if workspace_mode() else False)
        query = self.search(query, filters, GtfsAgencies.agency_name)
        return await self.page(query, filters, [GtfsAgencies.id.desc()], lambda row: AgencyListItem(**row),
                               ['saved_work'], window)

    async def agency_work_count(self, kind, agency_id):
        model = WORK_MODELS[kind]
        if kind == 'gtfs-routes':
            # Routes have no personal workspace. Use the canonical attribution.
            ctx = work_context(kind)
            return await self.db.scalar(select(func.count()).select_from(ctx).where(ctx.c.agency_id == agency_id))
        keys = select(model.id)
        if kind == 'auxiliary-trips':
            keys = keys.where(model.status != 'gtfs')
        direct = direct_work_agencies(kind, keys)
        count = await self.db.scalar(select(func.count()).select_from(direct).where(direct.c.agency_id == agency_id))
        cursor = await self.db.stream_scalars(select(direct.c.id).where(direct.c.agency_id.is_(None)))
        try:
            async for ids in cursor.partitions(CONTEXT_BATCH_SIZE):
                ctx = context_for_ids(kind, ids)
                count += await self.db.scalar(select(func.count()).select_from(ctx).where(ctx.c.agency_id == agency_id))
        finally:
            await cursor.close()
        return count

    async def overview(self, filters):
        window = self.window(filters, default=True)
        distribution = {}
        def add(agency, name, field, count, scope=None):
            if filters.agency_id is not None and agency != filters.agency_id:
                return
            scope = scope or ('agency' if agency is not None else 'unknown')
            key = (scope, agency)
            item = distribution.setdefault(key, AgencyDistribution(agency_scope=scope, agency_id=agency, agency_name=name))
            setattr(item, field, getattr(item, field) + count)
        current_scope = case((and_(Users.role == 'supervisor', Users.company_id.is_(None)), 'global'),
                             (Users.company_id.is_not(None), 'agency'), else_='unknown')
        for agency, name, scope, count in await self.db.execute(select(Users.company_id, GtfsAgencies.agency_name, current_scope, func.count()).outerjoin(
            GtfsAgencies, GtfsAgencies.id == Users.company_id).group_by(Users.company_id, GtfsAgencies.agency_name, current_scope)):
            add(agency, name, 'current_users', count, scope)
        active = select(Users.company_id, GtfsAgencies.agency_name, current_scope, func.count(func.distinct(Users.id))).outerjoin(
            GtfsAgencies, GtfsAgencies.id == Users.company_id).join(AuthSessions, AuthSessions.user_id == Users.id).where(
                self.valid_sessions(), AuthSessions.last_seen_at >= self.now - timedelta(minutes=15)).group_by(Users.company_id, GtfsAgencies.agency_name, current_scope)
        for agency, name, scope, count in await self.db.execute(active):
            add(agency, name, 'active_users_last_15_minutes', count, scope)
        for action, field in [('auth.login_succeeded', 'login_successes'), ('simulation.submitted', 'simulation_submissions')]:
            # Only an immutable verified global-login snapshot establishes this
            # scope. Never infer historical scope from today's user/role.
            scope = case((AuditEvents.resource_agency_id.is_not(None), 'agency'),
                (and_(AuditEvents.action == 'auth.login_succeeded', AuditEvents.actor_kind == 'user',
                      AuditEvents.actor_role == 'supervisor', AuditEvents.actor_agency_id.is_(None),
                      AuditEvents.actor_agency_name.is_(None)), 'global'), else_='unknown')
            query = self.dates(select(AuditEvents.resource_agency_id, func.max(AuditEvents.resource_agency_name), scope, func.count()).where(
                self.retained_events(), AuditEvents.action == action), AuditEvents.occurred_at, window).group_by(AuditEvents.resource_agency_id, scope)
            for agency, name, context_scope, count in await self.db.execute(query):
                add(agency, name, field, count, context_scope)
        statuses = {}
        for kind in ('prediction', 'optimization'):
            statuses[kind] = dict(total=0, pending=0, running=0, completed=0, failed=0, other=0)
            counts = await run_status_counts(self.db, kind, window, filters.agency_id)
            for agency, name, status, count in counts:
                key = status if status in statuses[kind] and status != 'total' else 'other'
                statuses[kind][key] += count
                statuses[kind]['total'] += count
                add(agency, name, kind + '_runs', count)
        security = self.dates(select(func.count()).select_from(AuditEvents).where(self.retained_events(), AuditEvents.category == 'security',
            AuditEvents.outcome.in_(('failed','denied'))), AuditEvents.occurred_at, window)
        if filters.agency_id:
            security = security.where(AuditEvents.resource_agency_id == filters.agency_id)
        items = sorted(distribution.values(), key=lambda i: (str(i.agency_id or ''), i.agency_scope))
        work_counts = None
        if filters.agency_id is not None:
            # These short attribution queries run in batches. Compiling their
            # expressions with PostgreSQL JIT costs more than evaluating them.
            await self.db.execute(text("SET LOCAL jit = off"))
            work_counts = {kind: await self.agency_work_count(kind, filters.agency_id) for kind in WORK_MODELS}
        return Overview(current_work_counts=work_counts, **{'from': window[0], 'to': window[1]},
                        active_users_last_15_minutes=sum(i.active_users_last_15_minutes for i in items),
                        login_successes=sum(i.login_successes for i in items), simulation_submissions=sum(i.simulation_submissions for i in items),
                        security_rejections=await self.db.scalar(security), prediction_runs=statuses['prediction'], optimization_runs=statuses['optimization'],
                        agency_distribution=items, attribution_bases={'active_users': 'current_affiliation', 'logins': 'login_time_agency',
                                                                      'saved_work': 'recorded_then_preserved_then_workspace_then_consistently_derived_agency'},
                        meta=self.meta(['logins', 'submissions', 'security_rejections', 'sessions', 'saved_work'], window))

    async def detail_audit(self, section, resource_type, resource_id, *, owner=None, agency=None, agency_name=None):
        # Release the snapshot connection before acquiring a writer, even with a
        # one-connection pool. The response has already been fully materialized.
        await self.db.rollback()
        actor = self.actor
        async def write():
            async with self.sessions() as db:
                db.add(AuditEvents(category='activity', action='supervision.detail_viewed', outcome='succeeded', actor_kind='user',
                    actor_user_id=actor.user_id, actor_role=actor.role, actor_agency_id=actor.agency_id, actor_agency_name=actor.agency_name,
                    owner_user_id=owner, resource_agency_id=agency, resource_agency_name=agency_name,
                    resource_type=resource_type, resource_id=resource_id, session_id=actor.session_id, request_id=actor.request_id,
                    operation_id=actor.operation_id, event_metadata={'section': section},
                    deduplication_key=f'supervision:{actor.request_id}:{resource_type}:{resource_id}'))
                await db.commit()
        try:
            await asyncio.wait_for(write(), timeout=self.audit.settings.storage_timeout_seconds)
        except (SQLAlchemyError, TimeoutError):
            self.audit.note_failure()
            raise unavailable() from None
        self.audit.note_success()
