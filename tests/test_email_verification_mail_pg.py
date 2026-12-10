"""Real SQL/crypto with restricted logins; SMTP is a recording test boundary."""
import asyncio
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, insert, select

from app.models import EmailVerificationRequests as Requests, EmailVerificationJobs as Jobs, EmailVerificationTokens as Tokens, GtfsAgencies
from app.services.recovery_crypto import RecoveryError
from app.services.recovery_worker import user_snapshot
from app.services.verification_crypto import (
    credential_binding, email_identity, proof_binding, proof_digest,
    seal_request, seal_job, unseal_job,
)
from app.services.verification_worker import claim, process_one, prepare, ready_for_send, finish, cleanup, status
from test_email_verification_mail import verification_settings
from test_email_verification_storage_pg import installed, database, service, seed_owner
from test_support.database_preservation import database_snapshot, assert_database_preserved


async def enqueue(db, config, *, purpose='registration', kind='verification_link', address='person@example.com',
                  user=None, inviter=None, age=timedelta(), scenario=None, state='queued', attempt=0, prepared=False, expired_lease=False):
    async with db.admin_sessions() as session, session.begin():
        now=await session.scalar(select(func.clock_timestamp()))
        created=now-age
        subject=await user_snapshot(session,user or inviter) if user or inviter else None
        agency=subject['company_id'] if subject else await session.scalar(select(GtfsAgencies.id).limit(1))
        req=dict(id=uuid4(),purpose=purpose,agency_id=agency,
                 user_id=user,inviter_id=inviter,requested_role='analyst' if purpose!='email_change' else None,
                 email_hash=email_identity(address,config,config.active_binding_key),binding_key_version=config.active_binding_key,
                 created_at=created,expires_at=created+timedelta(hours=24))
        if purpose in {'email_change','invitation'}:
            req['credential_binding']=credential_binding(subject,config,config.active_binding_key)
        else:req['credential_binding']=None
        req.update(seal_request({'email':address,'language':'it','full_name':'Proposed name'},req['id'],purpose,config))
        await session.execute(insert(Requests).values(**req))
        id=uuid4()
        payload={'email':address,'language':'it'}
        if kind=='email_changed_notice':payload['user_id']=str(user)
        if prepared and kind=='verification_link':payload['token']='A'*43
        values=dict(id=id,request_id=req['id'],purpose=purpose,delivery_kind=kind,request_created_at=created,
                    created_at=created,expires_at=req['expires_at'],state=state,attempt_count=attempt,
                    next_attempt_at=created,**seal_job(payload,id,purpose,kind,config))
        if prepared:values['prepared_at']=created+timedelta(seconds=1)
        if state=='processing':
            end=min(now-timedelta(seconds=5) if expired_lease else now+timedelta(seconds=10),req['expires_at']-timedelta(seconds=1))
            values.update(lease_id=uuid4(),lease_started_at=end-timedelta(seconds=30),lease_expires_at=end)
        if scenario=='unknown':values['request_id']=None
        if scenario=='corrupt':values['payload_ciphertext']=b'x'*4112
        await session.execute(insert(Jobs).values(**values))
        if prepared and kind=='verification_link':
            await session.execute(insert(Tokens).values(request_id=req['id'],job_id=id,purpose=purpose,
                token_hash=proof_digest(payload['token']),credential_binding=proof_binding(req,config,config.active_binding_key),
                binding_key_version=config.active_binding_key,created_at=created,expires_at=req['expires_at']))
        return id,req['id']


async def terminal_request(c,id,*,consumed=False):
    field='consumed_at' if consumed else 'invalidated_at'
    await c.execute(f'UPDATE public.email_verification_requests SET {field}=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=$1',id)


@pytest.mark.asyncio
async def test_restricted_worker_sends_one_verification_without_creating_or_changing_users(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    before=await database_snapshot(c)
    id,request=await enqueue(db,config)
    sender=AsyncMock()
    async with service(db,'worker') as (sessions,_):
        assert await process_one(sessions,config,sender=sender)
    assert sender.await_count==1
    payload=sender.call_args.args[1]
    proof=await c.fetchrow('SELECT * FROM public.email_verification_tokens WHERE job_id=$1',id)
    assert proof['token_hash']==proof_digest(payload['token'])
    assert proof['expires_at']==proof['created_at']+timedelta(hours=24)
    row=await c.fetchrow('SELECT * FROM public.email_verification_jobs WHERE id=$1',id)
    assert row['state']=='sent' and row['payload_ciphertext'] is None and row['payload_nonce'] is None
    after=await database_snapshot(c)
    for name in before['tables']:
        if not name.startswith('public.email_verification_'):
            assert before['tables'][name]==after['tables'][name],name
    assert not await c.fetchval('SELECT consumed_at IS NOT NULL FROM public.email_verification_requests WHERE id=$1',request)


@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['unknown','corrupt','cancelled','registered','wrong_recipient','wrong_key'])
async def test_invalid_or_ineligible_jobs_never_send_or_grant_authority(installed,scenario):
    db,_,_=installed;c=db.connection;config=verification_settings()
    id,request=await enqueue(db,config,scenario=scenario)
    if scenario=='cancelled':await terminal_request(c,request)
    if scenario=='registered':
        _,user=await seed_owner(c)
        await c.execute("UPDATE public.users SET email='person@example.com' WHERE id=$1",user)
    if scenario=='wrong_recipient':
        # A correctly authenticated job for an unauthorized recipient is still refused.
        row=await c.fetchrow('SELECT * FROM public.email_verification_jobs WHERE id=$1',id)
        # A queued row's envelope cannot be rewritten by UPDATE: build this
        # mismatch under a live claim, where the SQL preparation guard allows it.
        await c.execute("UPDATE public.email_verification_jobs SET state='processing',attempt_count=1,lease_id=$2,lease_started_at=clock_timestamp(),lease_expires_at=clock_timestamp()+interval '30 seconds' WHERE id=$1",id,uuid4())
        changed=seal_job({'email':'other@example.com','language':'it'},id,row['purpose'],row['delivery_kind'],config)
        await c.execute('UPDATE public.email_verification_jobs SET payload_ciphertext=$2,payload_nonce=$3,encryption_key_version=$4 WHERE id=$1',id,*[changed[k] for k in ['payload_ciphertext','payload_nonce','encryption_key_version']])
        async with service(db,'worker') as (sessions,_):
            row=await c.fetchrow('SELECT * FROM public.email_verification_jobs WHERE id=$1',id)
            from app.services.verification_crypto import VerificationError
            with pytest.raises(VerificationError):await prepare(sessions,row,config)
        return
    if scenario=='wrong_key':config.encryption_keys={}
    sender=AsyncMock()
    async with service(db,'worker') as (sessions,_):await process_one(sessions,config,sender=sender)
    sender.assert_not_awaited()
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_tokens')==0
    assert await c.fetchval('SELECT payload_ciphertext FROM public.email_verification_jobs WHERE id=$1',id) is None


@pytest.mark.asyncio
async def test_temporary_failure_keeps_the_prepared_token_expiry_and_stable_context(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    id,_=await enqueue(db,config)
    sender=AsyncMock(side_effect=RecoveryError('mail_temporary'))
    async with service(db,'worker') as (sessions,_):await process_one(sessions,config,sender=sender)
    row=await c.fetchrow('SELECT * FROM public.email_verification_jobs WHERE id=$1',id)
    assert row['state']=='retry' and row['attempt_count']==1
    assert row['next_attempt_at']>=row['prepared_at']+timedelta(seconds=30)
    assert unseal_job(row,config)['token']==sender.call_args.args[1]['token']
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_tokens')==1


@pytest.mark.asyncio
async def test_due_retry_reuses_a_crash_persisted_proof_without_minting_another(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    id,_=await enqueue(db,config,age=timedelta(minutes=5),state='retry',attempt=1,prepared=True)
    sender=AsyncMock()
    async with service(db,'worker') as (sessions,_):await process_one(sessions,config,sender=sender)
    assert sender.call_args.args[1]['token']=='A'*43
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_tokens')==1
    assert await c.fetchval('SELECT state FROM public.email_verification_jobs WHERE id=$1',id)=='sent'


@pytest.mark.asyncio
async def test_stale_worker_cannot_finalize_or_invalidate_another_lease(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    id,_=await enqueue(db,config,age=timedelta(minutes=5),state='processing',attempt=1,prepared=True,expired_lease=True)
    old=await c.fetchrow('SELECT * FROM public.email_verification_jobs WHERE id=$1',id)
    async with service(db,'worker') as (sessions,_):
        new=await claim(sessions)
        assert new['lease_id']!=old['lease_id']
        assert not await finish(sessions,old,'discarded')
        assert (await prepare(sessions,new,config))['token']=='A'*43
    assert await c.fetchval('SELECT invalidated_at FROM public.email_verification_tokens WHERE job_id=$1',id) is None


@pytest.mark.asyncio
async def test_parallel_workers_claim_only_one_job_and_send_once(installed):
    db,_,_=installed;config=verification_settings();await enqueue(db,config)
    sender=AsyncMock()
    async with service(db,'worker') as (sessions,_):
        results=await asyncio.gather(process_one(sessions,config,sender=sender),process_one(sessions,config,sender=sender))
    assert results.count(True)==1 and sender.await_count==1


@pytest.mark.asyncio
@pytest.mark.parametrize('expired',[False,True])
async def test_expired_payloads_and_crashed_last_attempt_are_erased_without_fourth_send(installed,expired):
    db,_,_=installed;c=db.connection;config=verification_settings()
    id,_=await enqueue(db,config,age=timedelta(hours=25) if expired else timedelta(minutes=5),
                       state='processing',attempt=3,prepared=True,expired_lease=True)
    sender=AsyncMock()
    async with service(db,'worker') as (sessions,_):assert not await process_one(sessions,config,sender=sender)
    sender.assert_not_awaited()
    row=await c.fetchrow('SELECT * FROM public.email_verification_jobs WHERE id=$1',id)
    assert row['state']==('expired' if expired else 'failed') and row['payload_ciphertext'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('purpose',['email_change','invitation'])
@pytest.mark.parametrize('change',[False,True])
async def test_authority_is_rechecked_before_delivery(installed,purpose,change):
    db,_,_=installed;c=db.connection;config=verification_settings()
    agency,user=await seed_owner(c)
    await c.execute("UPDATE public.users SET role='admin',email='owner@example.com' WHERE id=$1",user)
    id,_=await enqueue(db,config,purpose=purpose,user=user if purpose=='email_change' else None,inviter=user if purpose=='invitation' else None)
    if change:await c.execute("UPDATE public.users SET password_hash='changed' WHERE id=$1",user)
    sender=AsyncMock()
    async with service(db,'worker') as (sessions,_):await process_one(sessions,config,sender=sender)
    assert sender.await_count==(0 if change else 1)


@pytest.mark.asyncio
async def test_consumed_or_revoked_prepared_token_is_not_sent_again(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    id,_=await enqueue(db,config,age=timedelta(minutes=5),state='retry',attempt=1,prepared=True)
    await c.execute('UPDATE public.email_verification_tokens SET invalidated_at=clock_timestamp() WHERE job_id=$1',id)
    sender=AsyncMock()
    async with service(db,'worker') as (sessions,_):await process_one(sessions,config,sender=sender)
    sender.assert_not_awaited()
    assert await c.fetchval('SELECT state FROM public.email_verification_jobs WHERE id=$1',id)=='discarded'


@pytest.mark.asyncio
async def test_notification_survives_a_later_password_change_and_has_no_token(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    _,user=await seed_owner(c);await c.execute("UPDATE public.users SET email='original@example.com' WHERE id=$1",user)
    id,request=await enqueue(db,config,purpose='email_change',kind='email_changed_notice',address='old@example.com',user=user)
    await terminal_request(c,request,consumed=True)
    await c.execute("UPDATE public.users SET email='new@example.com',password_hash='changed' WHERE id=$1",user)
    sender=AsyncMock()
    async with service(db,'worker') as (sessions,_):await process_one(sessions,config,sender=sender)
    assert sender.await_count==1 and sender.call_args.args[1]['email']=='old@example.com'
    assert 'token' not in sender.call_args.args[1]
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_tokens')==0


@pytest.mark.asyncio
async def test_cleanup_preview_preserves_every_value_and_apply_leaves_live_proofs_intact(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    live,_=await enqueue(db,config)
    expired,_=await enqueue(db,config,age=timedelta(hours=25))
    # Sending creates a live proof whose encrypted job is terminal but must not be deleted.
    async with service(db,'worker') as (sessions,_):await process_one(sessions,config,sender=AsyncMock())
    before=await database_snapshot(c)
    async with service(db,'maintainer') as (sessions,_):
        result=await cleanup(sessions)
        assert not result['apply'] and result['expired_requests']==1
        assert_database_preserved(before,await database_snapshot(c))
        result=await cleanup(sessions,apply=True)
        assert result['apply']
        summary=await status(sessions)
    assert await c.fetchval('SELECT id FROM public.email_verification_jobs WHERE id=$1',expired) is None
    assert await c.fetchval('SELECT id FROM public.email_verification_jobs WHERE id=$1',live)==live
    assert 'email' not in json_keys(summary) and 'token_hash' not in json_keys(summary)


def json_keys(value):
    import json
    return json.dumps(value)


@pytest.mark.asyncio
async def test_binding_changes_after_preparation_are_rejected_before_smtp(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    _,user=await seed_owner(c)
    await enqueue(db,config,purpose='email_change',user=user)
    async with service(db,'worker') as (sessions,_):
        row=await claim(sessions)
        assert await prepare(sessions,row,config)
        await c.execute("UPDATE public.users SET password_hash='changed-after-prepare' WHERE id=$1",user)
        assert await ready_for_send(sessions,row,config) is None
        assert await finish(sessions,row,'discarded')
    assert await c.fetchval('SELECT invalidated_at IS NOT NULL FROM public.email_verification_tokens WHERE job_id=$1',row['id'])


@pytest.mark.asyncio
async def test_permanent_provider_failure_is_redacted_and_not_retried(installed,caplog):
    db,_,_=installed;c=db.connection;config=verification_settings()
    id,_=await enqueue(db,config)
    sender=AsyncMock(side_effect=RecoveryError('private-provider-recipient-token-canary'))
    async with service(db,'worker') as (sessions,_):await process_one(sessions,config,sender=sender)
    assert await c.fetchval('SELECT state FROM public.email_verification_jobs WHERE id=$1',id)=='failed'
    assert await c.fetchval('SELECT payload_ciphertext FROM public.email_verification_jobs WHERE id=$1',id) is None
    assert 'private-provider-recipient-token-canary' not in caplog.text
    assert 'person@example.com' not in caplog.text


@pytest.mark.asyncio
async def test_cancelled_send_leaves_a_persisted_prepared_lease_for_recovery(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    id,_=await enqueue(db,config)
    async with service(db,'worker') as (sessions,_):
        with pytest.raises(asyncio.CancelledError):
            await process_one(sessions,config,sender=AsyncMock(side_effect=asyncio.CancelledError()))
    row=await c.fetchrow('SELECT * FROM public.email_verification_jobs WHERE id=$1',id)
    assert row['state']=='processing' and row['prepared_at'] and row['lease_id']
    assert unseal_job(row,config)['token']
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_tokens WHERE job_id=$1',id)==1


@pytest.mark.asyncio
async def test_cleanup_preserves_a_pending_old_address_notification_until_delivery(installed):
    db,_,_=installed;c=db.connection;config=verification_settings()
    _,user=await seed_owner(c)
    id,request=await enqueue(db,config,purpose='email_change',kind='email_changed_notice',address='old@example.com',user=user)
    await terminal_request(c,request,consumed=True)
    async with service(db,'maintainer') as (sessions,_):await cleanup(sessions,apply=True)
    assert await c.fetchval('SELECT id FROM public.email_verification_jobs WHERE id=$1',id)==id
    async with service(db,'worker') as (sessions,_):
        sender=AsyncMock()
        assert await process_one(sessions,config,sender=sender)
        sender.assert_awaited_once()
    async with service(db,'maintainer') as (sessions,_):await cleanup(sessions,apply=True)
    assert not await c.fetchval('SELECT id FROM public.email_verification_requests WHERE id=$1',request)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode',['once','status','cleanup'])
async def test_service_command_runs_with_actual_restricted_credentials(installed,monkeypatch,capsys,mode):
    from app.core import config as configuration
    from scripts.email_verification_worker import run
    db,_,_=installed
    root=SimpleNamespace(email_verification=verification_settings(),password_recovery=None,
                         secret_key='unrelated-auth-secret',security_audit=None)
    monkeypatch.setattr(configuration,'get_settings',lambda **kwargs:root)
    monkeypatch.setenv('ELETTRA_CONFIG_FILE','explicit-test-configuration')
    principal='worker' if mode=='once' else 'maintainer'
    variable='EMAIL_VERIFICATION_WORKER_DATABASE_URL' if mode=='once' else 'EMAIL_VERIFICATION_MAINTENANCE_DATABASE_URL'
    async with service(db,principal) as (sessions,_):
        monkeypatch.setenv(variable,sessions.kw['bind'].url.render_as_string(hide_password=False))
        await run(SimpleNamespace(once=mode=='once',status=mode=='status',cleanup=mode=='cleanup',apply=False,batch_size=100))
    output=capsys.readouterr().out
    assert 'verification-local-only' not in output
    if mode!='once':
        import json
        assert isinstance(json.loads(output),dict)
