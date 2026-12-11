"""Personal workspace identity and the administrative scope of the account."""
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.core.config import get_cached_settings
from app.models import PersonalWorkspaces


def workspace_mode():
    return get_cached_settings().personal_workspaces_enabled


@dataclass(frozen=True)
class WorkspaceContext:
    id: UUID
    owner_id: UUID
    agency_id: UUID


async def owned_workspace(db, owner_id, workspace_id):
    row = await db.scalar(select(PersonalWorkspaces).where(
        PersonalWorkspaces.id == workspace_id, PersonalWorkspaces.owner_user_id == owner_id))
    if row is None:
        raise HTTPException(404, 'Workspace not found')
    return WorkspaceContext(row.id, owner_id, row.agency_id)


async def request_workspace(request, db, owner_id):
    values = request.headers.getlist('x-workspace-id')
    try:
        if len(values) != 1:
            raise ValueError()
        workspace_id = UUID(values[0])
    except ValueError:
        raise HTTPException(422, 'One valid X-Workspace-ID header is required') from None
    return await owned_workspace(db, owner_id, workspace_id)


def administrative_agency(account):
    # Controlled legacy affiliation; self-service workspace creation cannot modify it.
    if account.role != 'admin' or account.company_id is None:
        raise HTTPException(403, 'Agency administrator required')
    return account.company_id


# PostgreSQL enforces the same boundary for ORM queries, raw SQL, joins and pagination.
# SET LOCAL expires at transaction end. SQLAlchemy's hook reapplies it after a commit.
OPERATION_TABLES = ('buses_models','buses','depots','shifts','gtfs_trips','gtfs_stops',
                    'gtfs_stops_times','shifts_structures','elevation_profile_jobs')
SCOPED_PREFIXES = ('/api/v1/user/', '/api/v1/gtfs/', '/api/v1/simulation/',
                   '/api/v1/yearly-analysis', '/api/v1/economic/', '/api/v1/environmental/')


def is_workspace_route(path):
    return path.startswith(SCOPED_PREFIXES) or path == '/api/v1/agency/agencies/{agency_id}'


def apply_context(connection, context, catalog_admin):
    verified = connection.scalar(text("""
        SELECT EXISTS(SELECT FROM public.personal_workspaces w
          WHERE w.id=:ws AND w.owner_user_id=:owner AND w.agency_id=:agency)
          AND NOT EXISTS (SELECT FROM unnest(CAST(:tables AS text[])) AS n
            WHERE NOT coalesce(pg_catalog.row_security_active(to_regclass('public.'||n)),false))
    """), dict(ws=context.id, owner=context.owner_id, agency=context.agency_id, tables=list(OPERATION_TABLES)))
    if not verified:
        raise HTTPException(503, 'Workspace isolation unavailable')
    connection.execute(text("""
        SELECT set_config('elettra.workspace_id',:ws,true), set_config('elettra.workspace_owner',:owner,true),
               set_config('elettra.workspace_agency',:agency,true), set_config('elettra.catalog_admin',:admin,true)
    """), dict(ws=str(context.id),owner=str(context.owner_id),agency=str(context.agency_id),
               admin='on' if catalog_admin else 'off'))


@event.listens_for(Session, 'after_begin')
def restore_workspace(session, transaction, connection):
    context = session.info.get('personal_workspace')
    if context is not None and not transaction.nested:
        apply_context(connection, context, session.info['workspace_catalog_admin'])


async def bind_workspace(db, context, *, catalog_admin=False):
    if db.info.get('personal_workspace') not in (None, context):
        raise RuntimeError('A database session belongs to a single workspace')
    connection = await db.connection()
    await connection.run_sync(apply_context, context, catalog_admin)
    db.info.update(personal_workspace=context, workspace_catalog_admin=catalog_admin)


@dataclass(frozen=True)
class WorkspaceActor:
    """Only business routes receive this projection. The persisted Users identity stays intact."""
    id: UUID
    role: str
    company_id: UUID


async def business_actor(request, db, user):
    path = getattr(request.scope.get('route'), 'path', '')
    if user.role == 'supervisor' or not is_workspace_route(path):
        return user
    if not workspace_mode():
        if 'x-workspace-id' in request.headers:
            raise HTTPException(409, 'Workspace mode is disabled')
        return user
    context = await request_workspace(request, db, user.id)
    catalog_admin = (user.role == 'admin' and user.company_id == context.agency_id
                     and path.startswith('/api/v1/gtfs/gtfs-'))
    if path in ('/api/v1/gtfs/gtfs-routes/', '/api/v1/gtfs/gtfs-trips/', '/api/v1/gtfs/gtfs-stops/') and request.method == 'POST' and not catalog_admin:
        raise HTTPException(403, 'Administrative agency scope required')
    await bind_workspace(db, context, catalog_admin=catalog_admin)
    return WorkspaceActor(user.id,user.role,context.agency_id)


async def validate_workspace_policies(db):
    # An extra permissive policy could expose rows even when the expected policy exists.
    rows = (await db.execute(text("""
        SELECT c.relname, row_security_active(c.oid) AS active,
               array_agg(p.polname::text ORDER BY p.polname) AS policies
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_catalog.pg_policy p ON p.polrelid=c.oid
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[]))
        GROUP BY c.oid,c.relname"""), {'tables':list(OPERATION_TABLES)})).all()
    shared = {'buses','gtfs_trips','gtfs_stops','gtfs_stops_times'}
    if len(rows) != len(OPERATION_TABLES) or any(
        not r.active or set(r.policies) != ({'ws_scoped','ws_unscoped'} | ({'ws_shared_read'} if r.relname in shared else set()))
        for r in rows
    ):
        raise RuntimeError('Workspace row policies or runtime principal are unavailable')
