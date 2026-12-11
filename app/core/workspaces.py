"""Personal workspace identity and the administrative scope of the account."""
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select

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
