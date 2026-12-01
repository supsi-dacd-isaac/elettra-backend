"""Public recovery services. Caller-supplied identities never grant authority."""
import asyncio
from datetime import timedelta
from uuid import UUID,uuid4

from fastapi import HTTPException
from sqlalchemy import func,insert,select
from sqlalchemy.exc import SQLAlchemyError
from app.models import PasswordRecoveryJobs as Jobs, Users
from app.core.auth_attempts import AttemptLimit
from app.services.recovery_crypto import RecoveryError,binding,seal
from app.services.recovery_worker import USER_COLUMNS


def unavailable():
    return HTTPException(503,detail={'code':'password_reset_unavailable','message':'Password recovery is temporarily unavailable.'})


class RecoveryLimiter:
    def __init__(self,store,settings):
        self.store,self.settings=store,settings

    async def enforce(self,kind,request,*,subject):
        from app.core.rate_limit import _client_address
        import json
        if kind not in {'request','confirm'}:raise ValueError('Unsupported recovery budget')
        policy=self.settings.request_limits if kind=='request' else self.settings.confirm_limits
        namespace='password_reset_'+kind;address=_client_address(request)
        scopes=[AttemptLimit(namespace,'ip',address,policy.ip_limit,policy.window_seconds),
                AttemptLimit(namespace,'account',subject,policy.account_limit,policy.window_seconds),
                AttemptLimit(namespace,'pair',json.dumps([address,subject]),policy.pair_limit,policy.window_seconds),
                AttemptLimit(namespace+'_global','account','global',self.settings.request_global_limit if kind=='request' else self.settings.confirm_global_limit,policy.window_seconds)]
        if kind=='request':scopes.append(AttemptLimit(namespace+'_cooldown','account',subject,1,self.settings.request_cooldown_seconds))
        try:retry=await asyncio.wait_for(self.store.consume_limits(tuple(scopes),cleanup_batch_size=64),5)
        except (SQLAlchemyError,asyncio.TimeoutError):raise unavailable() from None
        if type(retry) is not int or retry<0:raise unavailable()
        if retry:raise HTTPException(429,detail='Too many requests. Please try again later.',headers={'Retry-After':str(retry)})


async def enqueue_request(db,email,language,settings):
    try:
        rows=(await db.execute(select(*USER_COLUMNS).where(func.lower(Users.email)==email).limit(2))).mappings().all()
        user=rows[0] if len(rows)==1 else None
        # Same query/envelope/insert/commit path for unknown and known emails.
        dummy=dict(id=UUID(int=0),email=email,password_hash='0'*60,role='analyst',company_id=None)
        version=settings.active_binding_key
        payload={'user_id':str(user['id']) if user else None,'email':user['email'] if user else email,
                 'language':language,'binding_key_version':version,'binding':binding(user or dummy,settings,version)}
        id=uuid4();now=await db.scalar(select(func.clock_timestamp()))
        await db.execute(insert(Jobs).values(id=id,user_id=user['id'] if user else None,purpose='reset_link',
            created_at=now,expires_at=now+timedelta(minutes=15),**seal(payload,id,'reset_link',settings)))
        await db.commit()
    except (SQLAlchemyError,RecoveryError):
        await db.rollback()
        raise unavailable() from None
