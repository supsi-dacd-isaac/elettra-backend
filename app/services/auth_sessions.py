"""Session issuance/revocation share the caller's account transaction."""

from datetime import timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from sqlalchemy import func, select, update

from app.models import AuthSessions, SupervisionState, Users
from app.services.identity_agency import verified_identity_agency


async def issue_login(db, user, request, *, audit, minutes, encode, captcha_verified):
    state = (await db.execute(select(SupervisionState))).scalar_one()
    if state.activated_at is None:
        raise RuntimeError('Activate session authentication before accepting logins.')
    now = await db.scalar(select(func.clock_timestamp()))
    # JWT NumericDate uses seconds; expiry and issued-at share the DB clock.
    created = now.replace(microsecond=0)
    expiry = created + timedelta(minutes=minutes)
    agency_id, agency = await verified_identity_agency(db, user)
    # Keep the legacy session format for an affiliated supervisor during the
    # expansion phase; the final cutover converts that account explicitly.
    login_role = None if user.role == 'supervisor' and agency_id is not None else user.role
    session = AuthSessions(id=uuid4(), user_id=user.id, agency_id_at_login=agency_id,
                           agency_name_at_login=agency, role_at_login=login_role, created_at=created,
                           last_seen_at=now, expires_at=expiry)
    db.add(session)
    await db.flush()
    await audit.activity(db, request, user, 'auth.login_succeeded', session_id=session.id, agency_name=agency,
                         metadata={'expires_at': expiry.isoformat(), 'captcha_verified': captcha_verified})
    token = encode({'sub': str(user.id), 'sid': str(session.id), 'iat': int(created.timestamp()), 'exp': int(expiry.timestamp())})
    return {'access_token': token, 'token_type': 'bearer'}


async def revoke_sessions(db, user, request, audit, reason, *, only_session=None, actor=None, anonymous=False):
    query = update(AuthSessions).where(AuthSessions.user_id == user.id, AuthSessions.ended_at.is_(None))
    if only_session is not None:
        query = query.where(AuthSessions.id == only_session)
    try:
        ids = list((await db.scalars(query.values(ended_at=func.clock_timestamp(), end_reason=reason)
                                   .returning(AuthSessions.id))).all())
    except SQLAlchemyError:
        await db.rollback()
        audit.note_failure()
        raise HTTPException(status_code=503, detail='Session storage is temporarily unavailable.') from None
    for sid in ids:
        await audit.activity(db, request, user, 'auth.logout' if reason == 'logout' else 'auth.session_revoked',
                             resource_type='auth_session', resource_id=sid,
                             metadata={} if reason == 'logout' else {'reason': reason}, actor=actor, **({'anonymous':True} if anonymous else {}))
    return len(ids)


async def lock_user(db, user_id):
    return (await db.execute(select(Users).where(Users.id == user_id).with_for_update()
                            .execution_options(populate_existing=True))).scalar_one()
