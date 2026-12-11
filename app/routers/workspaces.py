"""Account operations for the personal workspace selector and Settings."""
from uuid import UUID
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, DBAPIError, SQLAlchemyError
from sqlalchemy.dialects.postgresql import insert

from app.core.auth import get_current_user
from app.core.workspaces import owned_workspace, request_workspace, workspace_mode
from app.services.security_audit import get_security_audit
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


class WorkspaceRemovalEligibility(BaseModel):
    workspace_id: UUID
    removable: bool
    reasons: list[str]


class WorkspaceRemovalEligibilityList(BaseModel):
    workspaces: list[WorkspaceRemovalEligibility]


class WorkspaceRemovalResult(WorkspaceList):
    replacement_workspace_id: UUID
    account_company_id: UUID


async def removal_available(db, user):
    if user.role == 'supervisor':
        raise HTTPException(403, 'Personal workspace operation required')
    available = await db.scalar(text("""
        SELECT coalesce(has_function_privilege(current_user,
            to_regprocedure('public.ws_remove_empty_workspace(uuid,uuid)'),'EXECUTE'),false)
          AND coalesce(has_function_privilege(current_user,
            to_regprocedure('public.ws_removal_blockers(uuid,uuid)'),'EXECUTE'),false)
    """))
    if not available:
        raise HTTPException(503, detail={'code': 'workspace_removal_unavailable',
                                       'message': 'Company removal is temporarily unavailable.'})


@router.get('/removal', response_model=WorkspaceRemovalEligibilityList)
async def removal_eligibility(user=Depends(get_current_user), db=Depends(get_async_session)):
    try:
        await removal_available(db, user)
        rows = (await db.execute(text("""
            SELECT w.id AS workspace_id,public.ws_removal_blockers(:owner,w.id) AS reasons
            FROM public.personal_workspaces w JOIN public.gtfs_agencies a ON a.id=w.agency_id
            WHERE w.owner_user_id=:owner ORDER BY a.agency_name,w.id
        """), {'owner': user.id})).mappings().all()
        return {'workspaces': [
            {**row, 'removable': not row['reasons']} for row in rows
        ]}
    except SQLAlchemyError:
        raise HTTPException(503, detail={'code': 'workspace_removal_unavailable',
                                       'message': 'Company removal is temporarily unavailable.'}) from None


@router.delete('/{workspace_id}', response_model=WorkspaceRemovalResult)
async def remove_workspace(workspace_id: UUID, request: Request,
                           user=Depends(get_current_user), db=Depends(get_async_session),
                           audit=Depends(get_security_audit)):
    try:
        await removal_available(db, user)
        target = (await db.execute(items(user.id).where(PersonalWorkspaces.id == workspace_id))).mappings().first()
        if target is None:
            raise HTTPException(404, 'Workspace not found')
        previous_agency = user.company_id
        replacement = await db.scalar(text('SELECT public.ws_remove_empty_workspace(:owner,:workspace)'),
                                      {'owner': user.id, 'workspace': workspace_id})
        await db.refresh(user)
        subject = SimpleNamespace(id=user.id, role=user.role, company_id=target['agency_id'])
        changed = ['workspaces']
        if previous_agency != user.company_id:
            changed.append('company_id')
        await audit.activity(db, request, subject, 'account.updated', actor=user,
                             resource_type='workspace', resource_id=workspace_id,
                             agency_name=target['agency_name'], metadata={'changed_fields': changed})
        remaining = await list_workspaces(user, db)
        await db.commit()
        return {**remaining, 'replacement_workspace_id': replacement, 'account_company_id': user.company_id}
    except DBAPIError as error:
        await db.rollback()
        source = error.orig.__cause__ or error.orig
        code = getattr(source, 'sqlstate', None)
        if code == 'P0002':
            raise HTTPException(404, 'Workspace not found') from None
        reasons = [reason for reason in str(getattr(source, 'detail', '')).split(',')
                   if reason in {'last_workspace', 'has_resources', 'pending_work'}]
        if code == '23514' and reasons:
            raise HTTPException(409, detail={'code': 'workspace_removal_blocked', 'reasons': reasons,
                                           'message': 'This company cannot be removed.'}) from None
        if code in {'23503', '40001', '40P01'}:
            raise HTTPException(409, detail={'code': 'workspace_removal_conflict',
                                           'message': 'Company data changed. Refresh and try again.'}) from None
        raise HTTPException(503, detail={'code': 'workspace_removal_unavailable',
                                       'message': 'Company removal is temporarily unavailable.'}) from None
    except SQLAlchemyError:
        await db.rollback()
        raise HTTPException(503, detail={'code': 'workspace_removal_unavailable',
                                       'message': 'Company removal is temporarily unavailable.'}) from None
