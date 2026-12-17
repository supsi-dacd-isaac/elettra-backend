"""Dedicated supervisor-only, read-only endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.auth import require_supervisor
from app.core.config import get_cached_settings
from app.database import AsyncSessionLocal, get_async_session
from app.models import GtfsAgencies
from app.schemas.supervision import (
    AgencyFilters, AgencyListItem, AgencyOptions, AgencySummary, EventDetail, EventFilters, EventSummary, IdentityFilters, NoFilters, Overview,
    OverviewFilters, ResourceKind, RunFilters, RunKind, SessionFilters, SessionSummary,
    SupervisionPage, UserDetail, UserSummary, WorkDetail, WorkFilters, WorkSummary,
)
from app.services.security_audit import get_security_audit
from app.services.supervision import SupervisionReader, invalid, unavailable
from app.services.supervision_details import event_detail, user_detail, work_detail


router = APIRouter()


def get_supervision_sessions():
    return AsyncSessionLocal


async def get_reader(request: Request, user=Depends(require_supervisor), auth_db=Depends(get_async_session),
                     sessions=Depends(get_supervision_sessions), audit=Depends(get_security_audit)):
    keys = [key for key, _ in request.query_params.multi_items()]
    if len(keys) != len(set(keys)):
        invalid('Duplicate filters are unsupported.')
    actor = auth_db.info['work_actor']
    await auth_db.rollback()
    async with sessions() as db:
        try:
            # This is the first command in this transaction. Authentication's
            # presence update uses a separate, already released transaction.
            await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            await db.execute(text("SET LOCAL statement_timeout = '5s'"))
            reader = SupervisionReader(db, sessions, actor, audit, get_cached_settings().supervision,
                                       endpoint_templates=(route.path for route in request.app.routes if hasattr(route, 'path')))
            await reader.initialize()
            yield reader
        except (SQLAlchemyError, ValidationError):
            raise unavailable() from None


Reader = Annotated[SupervisionReader, Depends(get_reader)]


@router.get('/agency-options', response_model=AgencyOptions)
async def agency_options(filters: Annotated[NoFilters, Query()], user=Depends(require_supervisor),
                         db=Depends(get_async_session)):
    """Static name/ID directory, without historical coverage or work aggregates."""
    try:
        rows = await db.execute(select(GtfsAgencies.id, GtfsAgencies.agency_name.label('name'))
                                .order_by(GtfsAgencies.agency_name, GtfsAgencies.id))
        return AgencyOptions(items=[dict(row) for row in rows.mappings()])
    except SQLAlchemyError:
        raise unavailable() from None


@router.get('/overview', response_model=Overview)
async def overview(reader: Reader, filters: Annotated[OverviewFilters, Query()]):
    return await reader.overview(filters)


@router.get('/agencies', response_model=SupervisionPage[AgencySummary | AgencyListItem])
async def agencies(reader: Reader, filters: Annotated[AgencyFilters, Query()]):
    return await reader.agencies(filters)


@router.get('/users', response_model=SupervisionPage[UserSummary])
async def users(reader: Reader, filters: Annotated[IdentityFilters, Query()]):
    return await reader.users(filters)


@router.get('/users/{user_id}', response_model=UserDetail)
async def user(user_id: UUID, reader: Reader, filters: Annotated[NoFilters, Query()]):
    return await user_detail(reader, user_id)


@router.get('/sessions', response_model=SupervisionPage[SessionSummary])
async def sessions(reader: Reader, filters: Annotated[SessionFilters, Query()]):
    return await reader.sessions_list(filters)


@router.get('/events', response_model=SupervisionPage[EventSummary])
async def events(reader: Reader, filters: Annotated[EventFilters, Query()]):
    return await reader.events(filters)


@router.get('/events/{event_id}', response_model=EventDetail)
async def event(event_id: UUID, reader: Reader, filters: Annotated[NoFilters, Query()]):
    return await event_detail(reader, event_id)


@router.get('/runs', response_model=SupervisionPage[WorkSummary])
async def runs(reader: Reader, filters: Annotated[RunFilters, Query()]):
    return await reader.runs(filters)


@router.get('/runs/{kind}/{run_id}', response_model=WorkDetail)
async def run(kind: RunKind, run_id: UUID, reader: Reader, filters: Annotated[NoFilters, Query()]):
    return await work_detail(reader, kind, run_id)


@router.get('/analyses', response_model=SupervisionPage[WorkSummary])
async def analyses(reader: Reader, filters: Annotated[WorkFilters, Query()]):
    return await reader.works(filters, ['analysis'])


@router.get('/analyses/{analysis_id}', response_model=WorkDetail)
async def analysis(analysis_id: UUID, reader: Reader, filters: Annotated[NoFilters, Query()]):
    return await work_detail(reader, 'analysis', analysis_id)


@router.get('/resources/{kind}', response_model=SupervisionPage[WorkSummary])
async def resources(kind: ResourceKind, reader: Reader, filters: Annotated[WorkFilters, Query()]):
    return await reader.works(filters, [kind])


@router.get('/resources/{kind}/{resource_id}', response_model=WorkDetail)
async def resource(kind: ResourceKind, resource_id: UUID, reader: Reader, filters: Annotated[NoFilters, Query()]):
    return await work_detail(reader, kind, resource_id)
