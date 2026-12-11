"""Persistent, lease-fenced mail delivery; account authority stays in confirmation."""
import hmac
import logging
import secrets
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, insert, select, text, update, literal_column
from sqlalchemy.exc import SQLAlchemyError
from app.models import PasswordRecoveryJobs as Jobs, PasswordResetTokens as Tokens, Users
from app.core.account_security import account_security_snapshot, workspace_security_installed
from app.services.recovery_crypto import RecoveryError, binding, matches, seal, unseal, token_digest
from app.services.recovery_mail import send_mail

logger = logging.getLogger(__name__)
USER_COLUMNS = (Users.id, Users.email, Users.password_hash, Users.role, Users.company_id,
                literal_column("users.password_recovery_generation").label("recovery_generation"))


class LeaseLost(Exception):
    pass


async def status(sessions):
    """Aggregate metadata only, available to the restricted maintenance identity."""
    async with sessions() as db,db.begin():
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        rows=await db.execute(text("SELECT purpose,state,count(*) AS count FROM public.password_recovery_jobs GROUP BY purpose,state ORDER BY purpose,state"))
        age=await db.scalar(text("SELECT EXTRACT(epoch FROM clock_timestamp()-min(created_at)) FROM public.password_recovery_jobs WHERE completed_at IS NULL"))
        return {'jobs':[dict(r) for r in rows.mappings()], 'oldest_pending_seconds':max(0,int(age)) if age is not None else None}


async def user_snapshot(db, id):
    user = (await db.execute(select(*USER_COLUMNS).where(Users.id == UUID(str(id))))).mappings().first()
    if user is None or not await workspace_security_installed(db):
        return user
    security = await account_security_snapshot(db, user['id'])
    return {**user, 'company_id': security['security_agency_id'],
            'recovery_generation': security['recovery_generation']}


async def finish(sessions, row, state, *, retry=False):
    async with sessions() as db, db.begin():
        now = await db.scalar(select(func.clock_timestamp()))
        values = dict(state=state, lease_id=None, lease_started_at=None, lease_expires_at=None)
        if retry:
            values['next_attempt_at'] = now + timedelta(seconds=30 if row['attempt_count'] == 1 else 120)
        else:
            values.update(completed_at=now, payload_ciphertext=None, payload_nonce=None, encryption_key_version=None)
        await db.execute(update(Jobs).where(Jobs.id==row['id'], Jobs.state=='processing', Jobs.lease_id==row['lease_id']).values(**values))
        if state == 'discarded':
            await db.execute(update(Tokens).where(Tokens.job_id==row['id'], Tokens.consumed_at.is_(None), Tokens.invalidated_at.is_(None)).values(invalidated_at=now))


async def claim(sessions):
    async with sessions() as db, db.begin():
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        # Expired payloads and an exhausted/crashed last attempt are finalized
        # without issuing a fourth attempt. All updates are guarded by SQL 017.
        await db.execute(text("""WITH picked AS (
          SELECT id FROM public.password_recovery_jobs WHERE completed_at IS NULL AND
            (expires_at<=clock_timestamp() OR (state='processing' AND attempt_count=3 AND lease_expires_at<=clock_timestamp()))
          ORDER BY expires_at,id LIMIT 10 FOR UPDATE SKIP LOCKED)
          UPDATE public.password_recovery_jobs j SET state=CASE WHEN j.expires_at<=clock_timestamp() THEN 'expired' ELSE 'failed' END,
            completed_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL,
            lease_id=NULL,lease_started_at=NULL,lease_expires_at=NULL FROM picked WHERE j.id=picked.id"""))
        return (await db.execute(text("""WITH picked AS (
          SELECT id FROM public.password_recovery_jobs WHERE expires_at>clock_timestamp()+interval '16 seconds' AND attempt_count<3
            AND next_attempt_at<=clock_timestamp() AND (state IN ('queued','retry') OR (state='processing' AND lease_expires_at<=clock_timestamp()))
          ORDER BY next_attempt_at,created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
          UPDATE public.password_recovery_jobs j SET state='processing',attempt_count=attempt_count+1,
            lease_id=gen_random_uuid(),lease_started_at=clock_timestamp(),
            lease_expires_at=LEAST(clock_timestamp()+interval '30 seconds',expires_at)
          FROM picked WHERE j.id=picked.id RETURNING j.*"""))).mappings().first()


async def prepare(sessions, row, settings):
    payload = unseal(row, settings)
    if not payload.get('user_id'):
        return None
    async with sessions() as db, db.begin():
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        user = await user_snapshot(db, payload['user_id'])
        if row['purpose']=='reset_link' and payload.get('binding_key_version') not in settings.binding_keys:
            raise RecoveryError()
        if user is None or (row['purpose']=='reset_link' and (not matches(user, payload, settings) or user['email'] != payload['email'])):
            return None
        if row['prepared_at'] is None:
            if row['purpose'] == 'reset_link':
                payload['token'] = secrets.token_urlsafe(32)
                # FK checks precede the conditional job UPDATE. Do not hold a
                # job FOR UPDATE lock while waiting for an account-row lock.
                await db.execute(insert(Tokens).values(user_id=user['id'],job_id=row['id'],token_hash=token_digest(payload['token']),
                    credential_binding=bytes.fromhex(payload['binding']),binding_key_version=payload['binding_key_version'],
                    created_at=row['created_at'],expires_at=row['expires_at']))
            values = seal(payload,row['id'],row['purpose'],settings)
            values['prepared_at'] = await db.scalar(select(func.clock_timestamp()))
            changed = await db.execute(update(Jobs).where(Jobs.id==row['id'], Jobs.lease_id==row['lease_id'], Jobs.state=='processing',
                Jobs.prepared_at.is_(None),Jobs.lease_expires_at>func.clock_timestamp()).values(**values))
            if changed.rowcount != 1:
                raise LeaseLost()
        elif row['purpose'] == 'reset_link':
            token = (await db.execute(select(Tokens.token_hash,Tokens.consumed_at,Tokens.invalidated_at).where(Tokens.job_id==row['id']))).mappings().first()
            if not token or token['consumed_at'] or token['invalidated_at'] or not hmac.compare_digest(token['token_hash'],token_digest(payload.get('token',''))):
                return None
    return payload


async def process_one(sessions, settings, *, sender=send_mail):
    row = await claim(sessions)
    if row is None:
        return False
    try:
        payload = await prepare(sessions,row,settings)
        if payload is None:
            await finish(sessions,row,'discarded'); return True
        # Recheck immediately before external I/O, using a fresh committed
        # snapshot and the captured lease. A later credential change can still
        # make an in-flight email stale; confirmation always checks the binding.
        async with sessions() as db:
            ready = await db.scalar(select(Jobs.id).where(Jobs.id==row['id'], Jobs.lease_id==row['lease_id'], Jobs.state=='processing',
                Jobs.lease_expires_at>func.clock_timestamp()+text("interval '15 seconds'")))
            if not ready:
                raise LeaseLost()
            if row['purpose']=='reset_link' and not matches(await user_snapshot(db,payload['user_id']),payload,settings):
                await db.rollback()
                await finish(sessions,row,'discarded'); return True
        await sender(row,payload,settings)
        await finish(sessions,row,'sent')
    except LeaseLost:
        pass
    except (RecoveryError, SQLAlchemyError, ValueError, KeyError, TypeError) as exc:
        logger.error('Recovery mail delivery failed; message contents and provider diagnostics withheld')
        try:
            # Permanent cryptographic/configuration errors never expose data.
            temporary = isinstance(exc,SQLAlchemyError) or isinstance(exc,RecoveryError) and exc.code=='mail_temporary'
            await finish(sessions,row,'retry' if temporary and row['attempt_count']<3 else 'failed',retry=temporary and row['attempt_count']<3)
        except SQLAlchemyError:
            logger.error('Recovery mail state unavailable; persisted lease will expire')
    return True


async def cleanup(sessions, *, apply=False, batch_size=100):
    if not 1<=batch_size<=500:
        raise ValueError('Cleanup batch must be between 1 and 500')
    result = {'apply':apply}
    async with sessions() as db, db.begin():
        for table, predicate in [('password_reset_tokens', 'LEAST(expires_at,consumed_at,invalidated_at)<=clock_timestamp()'),
                                 ('password_recovery_jobs', 'expires_at<=clock_timestamp()')]:
            ids = list(await db.scalars(text(f'SELECT id FROM public.{table} WHERE {predicate} ORDER BY expires_at,id LIMIT :limit'), {'limit':batch_size}))
            result[table] = len(ids)
            if apply and ids:
                await db.execute(text(f'DELETE FROM public.{table} WHERE id=ANY(CAST(:ids AS uuid[]))'), {'ids':ids})
    return result
