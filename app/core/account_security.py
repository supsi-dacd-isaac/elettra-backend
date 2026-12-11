"""Stable account authority across automatic workspace reference replacements."""
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.models import Users


async def workspace_security_installed(db):
    return bool(await db.scalar(text(
        "SELECT to_regclass('public.workspace_account_security') IS NOT NULL"
        " OR to_regprocedure('public.ws_account_security(uuid)') IS NOT NULL"
        " OR EXISTS(SELECT FROM pg_constraint WHERE conrelid=to_regclass('public.users')"
        " AND conname='users_owned_workspace_fkey')"
    )))


async def account_security_snapshot(db, user_id):
    row = (await db.execute(text(
        "SELECT security_agency_id,recovery_generation FROM public.ws_account_security(:owner)"
    ), {'owner': user_id})).mappings().first()
    if row is None:
        raise SQLAlchemyError('Account security identity is unavailable')
    return row


async def load_account_security(db, user):
    user.has_workspace_security = await workspace_security_installed(db)
    user.security_agency_id = user.company_id
    if user.has_workspace_security:
        snapshot = await account_security_snapshot(db, user.id)
        user.security_agency_id = snapshot['security_agency_id']


def account_agency_column(account):
    """Use the same administrative affiliation for actor and managed accounts."""
    if not getattr(account, 'has_workspace_security', False):
        return Users.company_id
    security = func.public.ws_account_security(Users.id).table_valued(
        'security_agency_id', 'recovery_generation')
    return select(security.c.security_agency_id).scalar_subquery()
