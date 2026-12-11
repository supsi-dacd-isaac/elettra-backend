"""Public recovery services. Caller-supplied identities never grant authority."""
import asyncio
from datetime import timedelta
from uuid import UUID,uuid4

from fastapi import HTTPException
from sqlalchemy import func,insert,select,update,text
from sqlalchemy.exc import SQLAlchemyError,NoResultFound
from app.models import PasswordRecoveryJobs as Jobs, PasswordResetTokens as Tokens
from app.services.account_identity import matching_account_ids
from app.core.auth import eligible_account
from app.core.auth_attempts import AttemptLimit
from app.services.recovery_crypto import RecoveryError,binding,seal,token_digest
from app.services.recovery_worker import user_snapshot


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
        matches = await matching_account_ids(db, email)
        user = await user_snapshot(db, matches[0]) if len(matches) == 1 else None
        if user and (user['email'].strip().casefold() != email.strip().casefold()
                     or not await eligible_account(db, user['id'], user['email'], user['role'])):
            user = None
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


def invalid_link():
    return HTTPException(400,detail={'code':'password_reset_invalid','message':'This recovery link is invalid or has expired. Request a new link.'})


def validation_error(reason):
    return HTTPException(422,detail={'code':'password_reset_validation','reason':reason,'message':'Check the new password and confirmation.'})


def valid_reset_proof(proof,snap,now,settings):
    import hmac
    return bool(proof is not None and snap is not None and not proof.consumed_at and not proof.invalidated_at
        and proof.expires_at>now and proof.binding_key_version in settings.binding_keys
        and hmac.compare_digest(bytes(proof.credential_binding).hex(),binding(snap,settings,proof.binding_key_version)))


async def reset_identity(db,token,settings):
    """Identify only the account authorized by a live proof, without consuming it."""
    import re
    try:
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):raise invalid_link()
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        proof=(await db.execute(select(Tokens).where(Tokens.token_hash==token_digest(token)))).scalar_one_or_none()
        snap=await user_snapshot(db,proof.user_id) if proof is not None else None
        now=await db.scalar(select(func.clock_timestamp()))
        if (not valid_reset_proof(proof,snap,now,settings)
                or not await eligible_account(db, snap['id'], snap['email'], snap['role'])):
            raise invalid_link()
        return {'email':snap['email']}
    except (SQLAlchemyError,RecoveryError):
        raise unavailable() from None
    finally:
        await db.rollback()


async def confirm_reset(db,token,password,confirmation,language,settings,request,audit):
    import re
    from app.core.auth import get_password_hash
    from app.schemas.auth import validate_password_strength,validate_password_breach
    from app.services.auth_sessions import lock_user,revoke_sessions
    try:
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):raise invalid_link()
        await db.execute(text("SET LOCAL lock_timeout='5s'"))
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        digest=token_digest(token)
        candidate=(await db.execute(select(Tokens.user_id).where(Tokens.token_hash==digest))).scalar_one_or_none()
        if candidate is None:raise invalid_link()
        # All account operations take this lock first. Re-read the proof under it.
        try:user=await lock_user(db,candidate)
        except NoResultFound:raise invalid_link() from None
        proof=(await db.execute(select(Tokens).where(Tokens.token_hash==digest).with_for_update())).scalar_one_or_none()
        now=await db.scalar(select(func.clock_timestamp()))
        snap=await user_snapshot(db,user.id)
        if (not valid_reset_proof(proof,snap,now,settings)
                or not await eligible_account(db, snap['id'], snap['email'], snap['role'])):
            raise invalid_link()
        if password!=confirmation:raise validation_error('password_mismatch')
        try:encoded=password.encode('utf-8')
        except UnicodeError:raise validation_error('password_policy') from None
        if len(encoded)>72:raise validation_error('password_too_long')
        if '\x00' in password:raise validation_error('password_policy')
        try:
            validate_password_strength(password)
            await asyncio.wait_for(validate_password_breach(password),5)
        except ValueError:raise validation_error('password_policy') from None
        except asyncio.TimeoutError:raise unavailable() from None
        hashed=await asyncio.to_thread(get_password_hash,password)
        # Check expiry again after policy/hash work; a stale proof cannot commit.
        now=await db.scalar(select(func.clock_timestamp()))
        if now>=proof.expires_at:raise invalid_link()
        proof.consumed_at=now
        await db.flush()
        await db.execute(update(Tokens).where(Tokens.user_id==user.id,Tokens.id!=proof.id,
            Tokens.consumed_at.is_(None),Tokens.invalidated_at.is_(None)).values(invalidated_at=now))
        await db.execute(update(Jobs).where(Jobs.user_id==user.id,Jobs.purpose=='reset_link',Jobs.completed_at.is_(None)).values(
            state='discarded',completed_at=now,payload_ciphertext=None,payload_nonce=None,encryption_key_version=None,
            lease_id=None,lease_started_at=None,lease_expires_at=None))
        user.password_hash=hashed
        await db.flush()
        await revoke_sessions(db,user,request,audit,'password_changed',anonymous=True)
        await audit.activity(db,request,user,'account.password_changed',anonymous=True,metadata={'method':'password_recovery'})
        id=uuid4();created=await db.scalar(select(func.clock_timestamp()))
        payload={'user_id':str(user.id),'email':user.email,'language':language}
        await db.execute(insert(Jobs).values(id=id,user_id=user.id,purpose='password_changed_notice',created_at=created,
            expires_at=created+timedelta(minutes=15),**seal(payload,id,'password_changed_notice',settings)))
        await db.commit()
    except HTTPException as exc:
        await db.rollback()
        if exc.status_code==503:raise unavailable() from None
        raise
    except (SQLAlchemyError,RecoveryError):
        await db.rollback()
        raise unavailable() from None
