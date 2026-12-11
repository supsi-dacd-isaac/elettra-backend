"""Account operations for the personal workspace selector and Settings."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert

from app.core.auth import get_current_user
from app.core.workspaces import owned_workspace, request_workspace, workspace_mode
from app.database import get_async_session
from app.models import GtfsAgencies, PersonalWorkspacePreferences, PersonalWorkspaces


def enabled(_user=Depends(get_current_user)):
    if not workspace_mode():
        raise HTTPException(404, 'Workspaces unavailable')


router = APIRouter(dependencies=[Depends(enabled)])


class WorkspaceAgency(BaseModel):
    model_config = ConfigDict(extra='forbid')
    agency_id: UUID


class WorkspaceItem(BaseModel):
    id: UUID
    agency_id: UUID
    agency_name: str


class WorkspaceList(BaseModel):
    workspaces: list[WorkspaceItem]
    default_workspace_id: UUID


def items(owner):
    return select(PersonalWorkspaces.id, PersonalWorkspaces.agency_id, GtfsAgencies.agency_name).join(
        GtfsAgencies, GtfsAgencies.id == PersonalWorkspaces.agency_id
    ).where(PersonalWorkspaces.owner_user_id == owner)


@router.get('', response_model=WorkspaceList)
async def list_workspaces(user=Depends(get_current_user), db=Depends(get_async_session)):
    rows = (await db.execute(items(user.id).order_by(GtfsAgencies.agency_name, PersonalWorkspaces.id))).mappings().all()
    initial = next((r['id'] for r in rows if r['agency_id'] == user.company_id), None)
    if initial is None:
        raise HTTPException(503, 'Initial workspace unavailable')
    preference = await db.scalar(select(PersonalWorkspacePreferences.workspace_id).where(
        PersonalWorkspacePreferences.user_id == user.id))
    return {'workspaces': rows, 'default_workspace_id': preference if preference in {r['id'] for r in rows} else initial}


@router.post('', response_model=WorkspaceItem)
async def add_workspace(body: WorkspaceAgency, user=Depends(get_current_user), db=Depends(get_async_session)):
    if not await db.scalar(select(PersonalWorkspaces.id).where(
            PersonalWorkspaces.owner_user_id == user.id, PersonalWorkspaces.agency_id == user.company_id)):
        raise HTTPException(503, 'Initial workspace unavailable')
    if not await db.scalar(select(GtfsAgencies.id).where(GtfsAgencies.id == body.agency_id)):
        raise HTTPException(404, 'Agency not found')
    try:
        await db.execute(insert(PersonalWorkspaces).values(owner_user_id=user.id, agency_id=body.agency_id)
                         .on_conflict_do_nothing(index_elements=['owner_user_id', 'agency_id']))
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, 'Workspace could not be created') from None
    row = (await db.execute(items(user.id).where(PersonalWorkspaces.agency_id == body.agency_id))).mappings().one()
    await db.commit()
    return row


@router.get('/current', response_model=WorkspaceItem)
async def current_workspace(request: Request, user=Depends(get_current_user), db=Depends(get_async_session)):
    context = await request_workspace(request, db, user.id)
    return (await db.execute(items(user.id).where(PersonalWorkspaces.id == context.id))).mappings().one()


@router.put('/preference/{workspace_id}', status_code=204)
async def remember_workspace(workspace_id: UUID, user=Depends(get_current_user), db=Depends(get_async_session)):
    context = await owned_workspace(db, user.id, workspace_id)
    await db.execute(insert(PersonalWorkspacePreferences).values(user_id=user.id, workspace_id=context.id)
                     .on_conflict_do_update(index_elements=['user_id'], set_={'workspace_id': context.id}))
    await db.commit()
