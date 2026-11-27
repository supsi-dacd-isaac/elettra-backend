"""Session validity needed for safe privileged-role provisioning.

Login issuance, presence updates and general revocation events follow in step 4.
Before activation, ordinary legacy JWTs retain their existing behavior. A
supervisor always needs a persisted session, including before activation.
"""

import math
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select

from app.models import AuthSessions, SupervisionState


def invalid_session():
    return HTTPException(status_code=401, detail='Could not validate credentials',
                         headers={'WWW-Authenticate': 'Bearer'})


async def validate_session_auth_activation(db):
    activated = (await db.execute(select(SupervisionState.activated_at).where(SupervisionState.id.is_(True)))).scalar_one()
    if activated is None:
        raise RuntimeError('Activate session authentication with scripts.activate_session_auth before serving this revision.')


async def validate_session_binding(db, user, payload):
    sid = payload.get('sid')
    if sid is None:
        if user.role == 'supervisor':
            raise invalid_session()
        state = (await db.execute(select(SupervisionState))).scalar_one_or_none()
        if state is None or state.schema_version != 1:
            raise HTTPException(status_code=503, detail='Authentication is temporarily unavailable.')
        if state.activated_at is not None:
            raise invalid_session()
        return
    try:
        session_id = UUID(sid)
    except (ValueError, TypeError, AttributeError):
        raise invalid_session() from None
    if any(isinstance(payload.get(k), bool) or not isinstance(payload.get(k), (int, float))
           or not math.isfinite(payload[k]) for k in ('iat', 'exp')):
        raise invalid_session()
    session = (await db.execute(select(AuthSessions).where(
        AuthSessions.id == session_id, AuthSessions.user_id == user.id,
        AuthSessions.ended_at.is_(None), AuthSessions.expires_at > func.clock_timestamp(),
    ))).scalar_one_or_none()
    if (session is None or int(payload['iat']) < int(session.created_at.timestamp())
        or payload['exp'] > session.expires_at.timestamp()):
        raise invalid_session()
    return session
