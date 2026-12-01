from unittest.mock import AsyncMock
from uuid import uuid4
from datetime import timedelta

import pytest
from sqlalchemy import func,insert,select
from app.models import PasswordRecoveryJobs as Jobs, PasswordResetTokens as Tokens
from app.services.recovery_crypto import binding,seal,token_digest,unseal,RecoveryError
from app.services.recovery_worker import process_one,user_snapshot,prepare
from test_supervision_schema_pg import database,seed_owner
from test_password_recovery_storage_pg import recovery,service,job,token
from test_password_recovery_mail import recovery_settings


async def enqueue(db, settings, user=None, **fields):
    async with db.admin_sessions() as session,session.begin():
        snap=await user_snapshot(session,user) if user else None
        payload={'language':'it','email':snap['email'] if snap else 'unknown@example.invalid','user_id':str(user) if user else None,
                 'binding_key_version':'b1','binding':binding(snap,settings,'b1') if snap else '0'*64}
        payload.update(fields.pop('payload',{}))
        id=uuid4()
        now=await session.scalar(select(func.clock_timestamp()))
        purpose=fields.pop('purpose','reset_link')
        values=dict(id=id,user_id=user,purpose=purpose,created_at=now,expires_at=now+timedelta(minutes=15),**seal(payload,id,purpose,settings))
        values.update(fields)
        await session.execute(insert(Jobs).values(**values))
        return id


@pytest.mark.asyncio
async def test_worker_uses_restricted_login_and_erases_sent_payload_without_changing_account(recovery):
    c=recovery.connection;_,user=await seed_owner(c);settings=recovery_settings()
    before=await c.fetchrow('SELECT * FROM public.users WHERE id=$1',user)
    id=await enqueue(recovery,settings,user);sender=AsyncMock()
    async with service(recovery,'worker') as sessions:assert await process_one(sessions,settings,sender=sender)
    assert sender.await_count==1
    secret=sender.call_args.args[1]['token']
    saved=await c.fetchrow('SELECT * FROM public.password_reset_tokens WHERE job_id=$1',id)
    assert saved['token_hash']==token_digest(secret)
    assert saved['expires_at']==saved['created_at']+timedelta(minutes=15)
    row=await c.fetchrow('SELECT * FROM public.password_recovery_jobs WHERE id=$1',id)
    assert row['state']=='sent' and row['payload_ciphertext'] is None
    assert await c.fetchrow('SELECT * FROM public.users WHERE id=$1',user)==before


@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['unknown','changed','corrupt'])
async def test_ineligible_or_corrupt_jobs_never_send_mail(recovery,scenario):
    c=recovery.connection;_,user=await seed_owner(c);settings=recovery_settings()
    id=await enqueue(recovery,settings,None if scenario=='unknown' else user,
                     **({'payload_ciphertext':b'x'*4112} if scenario=='corrupt' else {}))
    if scenario=='changed':await c.execute("UPDATE public.users SET password_hash='changed' WHERE id=$1",user)
    sender=AsyncMock()
    async with service(recovery,'worker') as sessions:await process_one(sessions,settings,sender=sender)
    sender.assert_not_awaited()
    assert await c.fetchval('SELECT count(*) FROM public.password_reset_tokens')==0
    assert await c.fetchval('SELECT payload_ciphertext FROM public.password_recovery_jobs WHERE id=$1',id) is None


@pytest.mark.asyncio
async def test_transient_delivery_failure_retains_same_encrypted_prepared_secret_for_retry(recovery):
    c=recovery.connection;_,user=await seed_owner(c);settings=recovery_settings()
    id=await enqueue(recovery,settings,user)
    sender=AsyncMock(side_effect=RecoveryError('mail_temporary'))
    async with service(recovery,'worker') as sessions:
        await process_one(sessions,settings,sender=sender)
        row=await c.fetchrow('SELECT * FROM public.password_recovery_jobs WHERE id=$1',id)
        assert row['state']=='retry' and row['attempt_count']==1 and row['prepared_at'] is not None
        payload=await prepare(sessions,row,settings)
        assert payload['token']==sender.call_args.args[1]['token']
        assert row['next_attempt_at']>=row['prepared_at']+timedelta(seconds=30)
    assert await c.fetchval('SELECT count(*) FROM public.password_reset_tokens')==1


@pytest.mark.asyncio
async def test_completed_change_notification_survives_another_credential_change(recovery):
    c=recovery.connection;_,user=await seed_owner(c);settings=recovery_settings()
    await enqueue(recovery,settings,user,purpose='password_changed_notice')
    await c.execute("UPDATE public.users SET password_hash='another-password' WHERE id=$1",user)
    sender=AsyncMock()
    async with service(recovery,'worker') as sessions:await process_one(sessions,settings,sender=sender)
    assert sender.await_count==1 and 'token' not in sender.call_args.args[1]
