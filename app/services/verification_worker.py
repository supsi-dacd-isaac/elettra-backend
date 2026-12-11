"""Lease-fenced verification delivery; never create users or consume proofs."""
import asyncio
import hmac
import logging
import secrets
from datetime import timedelta

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from app.models import EmailVerificationJobs as Jobs, EmailVerificationRequests as Requests, EmailVerificationTokens as Tokens, GtfsAgencies
from app.services.account_identity import matching_account_ids
from app.services.recovery_crypto import RecoveryError
from app.services.recovery_worker import LeaseLost, user_snapshot
from app.services.verification_crypto import (
    VerificationError, credential_binding, email_identity, proof_binding,
    proof_digest, seal_job, unseal_job, unseal_request,
)
from app.services.verification_mail import send_mail

logger = logging.getLogger(__name__)
TERMINAL = ('sent', 'discarded', 'failed', 'expired')


async def eligible_payload(db, row, settings):
    if row['request_id'] is None:
        return None
    request = (await db.execute(select(Requests).where(Requests.id == row['request_id']))).scalar_one_or_none()
    if request is None:
        return None
    req = {column.name: getattr(request, column.name) for column in Requests.__table__.columns}
    now = await db.scalar(select(func.clock_timestamp()))
    if req['expires_at'] <= now:
        return None
    payload = unseal_job(row, settings)
    if row['delivery_kind'] == 'email_changed_notice':
        if req['purpose'] != 'email_change' or req['consumed_at'] is None or 'token' in payload or not payload.get('email'):
            return None
        user = await user_snapshot(db, req['user_id'])
        if user is None or payload.get('user_id') != str(req['user_id']):
            return None
        return req, payload
    if req['consumed_at'] is not None or req['invalidated_at'] is not None:
        return None
    original = unseal_request(req, settings)
    version = req['binding_key_version']
    if payload['email'] != original['email'] or not hmac.compare_digest(bytes(req['email_hash']), email_identity(original['email'], settings, version)):
        raise VerificationError()
    if req['agency_id'] and not await db.scalar(select(GtfsAgencies.id).where(GtfsAgencies.id == req['agency_id'])):
        return None
    if await matching_account_ids(db, payload['email']):
        return None
    if req['purpose'] in {'email_change', 'invitation'}:
        subject = await user_snapshot(db, req['user_id'] if req['purpose'] == 'email_change' else req['inviter_id'])
        if subject is None or not hmac.compare_digest(bytes(req['credential_binding']), credential_binding(subject, settings, version)):
            return None
        if req['purpose'] == 'invitation' and (subject['role'] != 'admin' or subject['company_id'] != req['agency_id']):
            return None
    elif req['purpose'] != 'registration':
        raise VerificationError()
    return req, payload


async def claim(sessions):
    async with sessions() as db, db.begin():
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        await db.execute(text("""WITH picked AS (
          SELECT id FROM public.email_verification_jobs WHERE completed_at IS NULL AND
            (expires_at<=clock_timestamp() OR (state='processing' AND attempt_count=3 AND lease_expires_at<=clock_timestamp()))
          ORDER BY expires_at,id LIMIT 10 FOR UPDATE SKIP LOCKED)
          UPDATE public.email_verification_jobs j SET state=CASE WHEN j.expires_at<=clock_timestamp() THEN 'expired' ELSE 'failed' END,
            completed_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL,
            lease_id=NULL,lease_started_at=NULL,lease_expires_at=NULL FROM picked WHERE j.id=picked.id"""))
        return (await db.execute(text("""WITH picked AS (
          SELECT id FROM public.email_verification_jobs WHERE expires_at>clock_timestamp()+interval '16 seconds' AND attempt_count<3
            AND next_attempt_at<=clock_timestamp() AND (state IN ('queued','retry') OR (state='processing' AND lease_expires_at<=clock_timestamp()))
          ORDER BY next_attempt_at,created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
          UPDATE public.email_verification_jobs j SET state='processing',attempt_count=attempt_count+1,
            lease_id=gen_random_uuid(),lease_started_at=clock_timestamp(),
            lease_expires_at=LEAST(clock_timestamp()+interval '30 seconds',expires_at)
          FROM picked WHERE j.id=picked.id RETURNING j.*"""))).mappings().first()


async def prepare(sessions, row, settings):
    async with asyncio.timeout(10):
        async with sessions() as db, db.begin():
            await db.execute(text("SET LOCAL statement_timeout='5s'"))
            current = (await db.execute(select(Jobs).where(
                Jobs.id == row['id'], Jobs.lease_id == row['lease_id'], Jobs.state == 'processing',
                Jobs.lease_expires_at > func.clock_timestamp(),
            ))).scalar_one_or_none()
            if current is None:
                raise LeaseLost()
            fresh = {column.name: getattr(current, column.name) for column in Jobs.__table__.columns}
            outcome = await eligible_payload(db, fresh, settings)
            if outcome is None:
                return None
            request, payload = outcome
            version = request['binding_key_version']
            if fresh['prepared_at'] is None:
                if row['delivery_kind'] == 'verification_link':
                    if 'token' in payload:
                        raise VerificationError()
                    payload['token'] = secrets.token_urlsafe(32)
                    await db.execute(insert(Tokens).values(
                        request_id=request['id'], job_id=row['id'], purpose=row['purpose'],
                        token_hash=proof_digest(payload['token']), credential_binding=proof_binding(request, settings, version),
                        binding_key_version=version, created_at=row['created_at'], expires_at=row['expires_at'],
                    ))
                values = seal_job(payload, row['id'], row['purpose'], row['delivery_kind'], settings)
                values['prepared_at'] = await db.scalar(select(func.clock_timestamp()))
                changed = await db.execute(update(Jobs).where(
                    Jobs.id == row['id'], Jobs.lease_id == row['lease_id'], Jobs.state == 'processing',
                    Jobs.prepared_at.is_(None), Jobs.lease_expires_at > func.clock_timestamp(),
                ).values(**values))
                if changed.rowcount != 1:
                    raise LeaseLost()
            elif row['delivery_kind'] == 'verification_link':
                token = (await db.execute(select(Tokens).where(Tokens.job_id == row['id']))).scalar_one_or_none()
                if (token is None or token.consumed_at or token.invalidated_at or token.binding_key_version != version
                        or not hmac.compare_digest(bytes(token.token_hash), proof_digest(payload.get('token')))
                        or not hmac.compare_digest(bytes(token.credential_binding), proof_binding(request, settings, version))):
                    return None
            return payload


async def finish(sessions, row, state, *, retry=False):
    async with sessions() as db, db.begin():
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        now = await db.scalar(select(func.clock_timestamp()))
        values = dict(state=state, lease_id=None, lease_started_at=None, lease_expires_at=None)
        if retry:
            values['next_attempt_at'] = now + timedelta(seconds=30 if row['attempt_count'] == 1 else 120)
        else:
            values.update(completed_at=now, payload_ciphertext=None, payload_nonce=None, encryption_key_version=None)
        changed = await db.execute(update(Jobs).where(
            Jobs.id == row['id'], Jobs.state == 'processing', Jobs.lease_id == row['lease_id'],
            Jobs.lease_expires_at > func.clock_timestamp(),
        ).values(**values))
        if changed.rowcount == 1 and state == 'discarded':
            await db.execute(update(Tokens).where(Tokens.job_id == row['id'], Tokens.consumed_at.is_(None),
                                                 Tokens.invalidated_at.is_(None)).values(invalidated_at=now))
        return changed.rowcount == 1


async def ready_for_send(sessions, row, settings):
    async with asyncio.timeout(10):
        async with sessions() as db, db.begin():
            await db.execute(text("SET LOCAL statement_timeout='5s'"))
            current = (await db.execute(select(Jobs).where(Jobs.id == row['id'], Jobs.lease_id == row['lease_id'],
                                                          Jobs.state == 'processing'))).scalar_one_or_none()
            if current is None:
                raise LeaseLost()
            fresh = {column.name: getattr(current, column.name) for column in Jobs.__table__.columns}
            eligible = await eligible_payload(db, fresh, settings)
            if eligible is None:
                return None
            request, payload = eligible
            if row['delivery_kind'] == 'verification_link':
                token = (await db.execute(select(Tokens).where(Tokens.job_id == row['id']))).scalar_one_or_none()
                if (token is None or token.consumed_at or token.invalidated_at
                        or token.binding_key_version != request['binding_key_version']
                        or not hmac.compare_digest(bytes(token.token_hash), proof_digest(payload.get('token')))
                        or not hmac.compare_digest(bytes(token.credential_binding), proof_binding(request, settings, token.binding_key_version))):
                    return None
            # This is deliberately the last database operation before external I/O.
            live = await db.scalar(select(Jobs.id).where(Jobs.id == row['id'], Jobs.lease_id == row['lease_id'],
                Jobs.state == 'processing', Jobs.lease_expires_at > func.clock_timestamp() + text("interval '16 seconds'")))
            if live is None:
                raise LeaseLost()
            return payload


async def process_one(sessions, settings, *, sender=send_mail):
    row = await claim(sessions)
    if row is None:
        return False
    try:
        if await prepare(sessions, row, settings) is None:
            await finish(sessions, row, 'discarded')
            return True
        payload = await ready_for_send(sessions, row, settings)
        if payload is None:
            await finish(sessions, row, 'discarded')
            return True
        await asyncio.wait_for(sender(row, payload, settings), 15)
        await finish(sessions, row, 'sent')
    except LeaseLost:
        pass
    except (RecoveryError, SQLAlchemyError, ValueError, KeyError, TypeError, TimeoutError) as error:
        logger.error('Verification mail delivery failed; message contents and provider diagnostics withheld')
        temporary = isinstance(error, (SQLAlchemyError, TimeoutError)) or isinstance(error, RecoveryError) and error.code == 'mail_temporary'
        retry = temporary and row['attempt_count'] < 3
        try:
            await finish(sessions, row, 'retry' if retry else 'failed', retry=retry)
        except (SQLAlchemyError, TimeoutError):
            logger.error('Verification mail state unavailable; persisted lease will expire')
    return True


async def status(sessions):
    """Aggregates only; no recipients, request IDs, digests, payloads or keys."""
    async with sessions() as db, db.begin():
        await db.execute(text("SET LOCAL statement_timeout='5s'"))
        rows = await db.execute(text('SELECT delivery_kind,state,count(*) AS count FROM public.email_verification_jobs GROUP BY delivery_kind,state ORDER BY delivery_kind,state'))
        age = await db.scalar(text('SELECT EXTRACT(epoch FROM clock_timestamp()-min(created_at)) FROM public.email_verification_jobs WHERE completed_at IS NULL'))
        expired = await db.scalar(text('SELECT count(*) FROM public.email_verification_requests WHERE expires_at<=clock_timestamp() AND consumed_at IS NULL AND invalidated_at IS NULL'))
        return {'jobs': [dict(row) for row in rows.mappings()],
                'oldest_pending_seconds': max(0, int(age)) if age is not None else None,
                'expired_pending_requests': expired}


async def cleanup(sessions, *, apply=False, batch_size=100):
    if isinstance(batch_size, bool) or not 1 <= batch_size <= 500:
        raise ValueError('Cleanup batch must be between 1 and 500')
    result = {'apply': apply}
    # Separate bounded transactions avoid holding token locks while waiting for
    # parent-request deletion. Parent cascades use request -> job -> proof order.
    phases = [
        ('expired_requests', 'email_verification_requests',
         'expires_at<=clock_timestamp() AND consumed_at IS NULL AND invalidated_at IS NULL'),
        ('requests', 'email_verification_requests',
         """(expires_at<=clock_timestamp() OR consumed_at IS NOT NULL OR invalidated_at IS NOT NULL)
         AND NOT EXISTS(SELECT 1 FROM public.email_verification_jobs j WHERE j.request_id=email_verification_requests.id
             AND j.delivery_kind='email_changed_notice' AND j.state IN ('queued','retry','processing') AND j.expires_at>clock_timestamp())"""),
        ('tokens', 'email_verification_tokens',
         """LEAST(expires_at,consumed_at,invalidated_at)<=clock_timestamp() OR EXISTS(
             SELECT 1 FROM public.email_verification_requests r WHERE r.id=email_verification_tokens.request_id
               AND (r.consumed_at IS NOT NULL OR r.invalidated_at IS NOT NULL))"""),
        ('jobs', 'email_verification_jobs',
         """expires_at<=clock_timestamp() OR (state IN ('sent','discarded','failed','expired') AND NOT EXISTS(
             SELECT 1 FROM public.email_verification_tokens t JOIN public.email_verification_requests r ON r.id=t.request_id
             WHERE t.job_id=email_verification_jobs.id AND t.consumed_at IS NULL AND t.invalidated_at IS NULL
               AND t.expires_at>clock_timestamp() AND r.consumed_at IS NULL AND r.invalidated_at IS NULL))"""),
    ]
    for name, table, predicate in phases:
        async with sessions() as db, db.begin():
            await db.execute(text("SET LOCAL statement_timeout='5s'"))
            # DELETE-only grants intentionally cannot SELECT FOR UPDATE on
            # jobs/proofs. Recheck eligibility at DELETE; SQL guards protect
            # live proofs/notices and concurrent cleanup remains idempotent.
            lock = ' FOR UPDATE SKIP LOCKED' if apply and name in {'expired_requests', 'requests'} else ''
            ids = list(await db.scalars(text(f'SELECT id FROM public.{table} WHERE {predicate} ORDER BY expires_at,id LIMIT :limit' + lock), {'limit': batch_size}))
            result[name] = len(ids)
            if apply and ids:
                params = {'ids': ids}
                if name == 'expired_requests':
                    changed = await db.execute(text('UPDATE public.email_verification_requests SET invalidated_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=ANY(CAST(:ids AS uuid[]))'), params)
                else:
                    changed = await db.execute(text(f'DELETE FROM public.{table} WHERE id=ANY(CAST(:ids AS uuid[])) AND ({predicate})'), params)
                result[name] = changed.rowcount
    return result
