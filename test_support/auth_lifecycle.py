"""Explicit seams for tests focused on CAPTCHA/authorization, not session SQL."""

import inspect
from unittest.mock import AsyncMock
from datetime import timedelta
from uuid import uuid4


def fake_audit():
    class Audit:
        activity = AsyncMock()
        rejected = AsyncMock()
        def note_success(self): pass
        def note_failure(self): pass
    return Audit()


def install_auth_fakes(application, *, issuer=True):
    from app.routers import auth
    from app.services.security_audit import get_security_audit
    audit = fake_audit()
    application.dependency_overrides[get_security_audit] = lambda: audit
    if issuer:
        async def issue(db, user, request, *, captcha_verified):
            token = auth.create_access_token(data={'sub': str(user.id)})
            if inspect.isawaitable(token):
                token = await token
            return {'access_token': token, 'token_type': 'bearer'}
        application.dependency_overrides[auth.get_login_session_issuer] = lambda: issue
    return audit


async def bound_token(db, user):
    """Seed a real session inside a rollback-owned domain-test transaction."""
    from sqlalchemy import select, func
    from app.core.auth import create_access_token
    from app.models import AuthSessions, GtfsAgencies
    now = await db.scalar(select(func.clock_timestamp()))
    created = now.replace(microsecond=0)
    expiry = created + timedelta(hours=1)
    agency = await db.scalar(select(GtfsAgencies.agency_name).where(GtfsAgencies.id == user.company_id))
    session = AuthSessions(id=uuid4(), user_id=user.id, agency_id_at_login=user.company_id,
                           agency_name_at_login=agency, created_at=created, last_seen_at=now, expires_at=expiry)
    db.add(session)
    await db.flush()
    return create_access_token({'sub': str(user.id), 'sid': str(session.id),
                                'iat': int(created.timestamp()), 'exp': int(expiry.timestamp())})
