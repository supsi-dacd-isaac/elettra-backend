"""Concurrency, hostile proofs and original business-data preservation."""
import asyncio
import json
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.core.auth import verify_password
from app.services.recovery_worker import process_one,prepare,finish,cleanup
from app.services.recovery_crypto import binding,token_digest
from test_supervision_schema_pg import database,seed_owner
from test_password_recovery_storage_pg import recovery,service,job,token
from test_password_recovery_mail import recovery_settings
from test_password_recovery_mail_pg import enqueue
from test_password_recovery_api_pg import public_api,request
from test_password_recovery_confirm_pg import reset_api,confirm,PASSWORD
from test_support.database_preservation import database_snapshot,assert_database_preserved


@pytest.mark.asyncio
async def test_concurrent_workers_claim_distinct_jobs_and_keep_one_proof_each(recovery):
    _,user=await seed_owner(recovery.connection);settings=recovery_settings();sender=AsyncMock()
    for _ in range(5):await enqueue(recovery,settings,user)
    async with service(recovery,'worker') as sessions:
        await asyncio.gather(*(process_one(sessions,settings,sender=sender) for _ in range(6)))
    assert sender.await_count==5
    assert len({call.args[0]['id'] for call in sender.call_args_list})==5
    assert len({call.args[1]['token'] for call in sender.call_args_list})==5
    assert await recovery.connection.fetchval('SELECT count(*) FROM public.password_reset_tokens')==5


@pytest.mark.asyncio
async def test_restart_after_ambiguous_smtp_reuses_exact_proof_and_original_deadline(recovery):
    c=recovery.connection;_,user=await seed_owner(c);settings=recovery_settings()
    id=await enqueue(recovery,settings,user)
    old=await c.fetchrow("UPDATE public.password_recovery_jobs SET state='processing',attempt_count=1,lease_id=$2,lease_started_at=clock_timestamp(),lease_expires_at=clock_timestamp()+interval '1 second' WHERE id=$1 RETURNING *",id,uuid4())
    async with service(recovery,'worker') as sessions:
        original=await prepare(sessions,old,settings)
        # SMTP may have accepted the original before process loss. No delivery
        # ACK was saved. A new worker recovers only after the old lease expires.
        await asyncio.sleep(1.05)
        sender=AsyncMock();assert await process_one(sessions,settings,sender=sender)
        assert sender.call_args.args[1]['token']==original['token']
        assert sender.call_args.args[0]['expires_at']==old['expires_at']
        await finish(sessions,old,'failed')  # stale owner cannot overwrite sent
    saved=await c.fetchrow('SELECT * FROM public.password_recovery_jobs WHERE id=$1',id)
    assert saved['state']=='sent' and saved['attempt_count']==2 and saved['payload_ciphertext'] is None
    assert await c.fetchval('SELECT count(*) FROM public.password_reset_tokens')==1


@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['expired','missing_binding_key','changed_agency','deleted_recreated'])
async def test_unusable_proofs_share_one_public_error_without_account_mutation(reset_api,scenario):
    x=reset_api
    if scenario=='expired':
        created=await x.c.fetchval("SELECT clock_timestamp()-interval '16 minutes'")
        mail=await job(x.c,x.user,created=created)
        proof='z'*43
        # Expired rows can be retained for cleanup but never consumed.
        await token(x.c,x.user,mail,token_hash=token_digest(proof))
    else:
        proof=await x.link()
        if scenario=='missing_binding_key':x.settings.binding_keys={}
        elif scenario=='changed_agency':
            agency,_=await seed_owner(x.c)
            await x.c.execute('UPDATE public.users SET company_id=$1 WHERE id=$2',agency,x.user)
        else:
            await x.c.execute('DELETE FROM public.users WHERE id=$1',x.user)
            _,replacement=await seed_owner(x.c)
            await x.c.execute('UPDATE public.users SET email=$1 WHERE id=$2',x.email,replacement)
    before=await database_snapshot(x.c)
    r=await confirm(x,proof);assert r.status_code==400 and r.json()['detail']['code']=='password_reset_invalid'
    after=await database_snapshot(x.c)
    # Rejection may append a bounded security signal/counter; business rows stay exact.
    for table,row in before['tables'].items():
        if table not in {'public.audit_events','public.auth_attempt_counters'}:assert after['tables'][table]==row


@pytest.mark.asyncio
@pytest.mark.parametrize('password',[PASSWORD+'\x00',PASSWORD+'\ud800',' Ås7!mNq-pR2 '])
async def test_passwords_are_exact_and_invalid_bcrypt_inputs_never_escape_as_500(reset_api,password):
    x=reset_api;proof=await x.link()
    if '\ud800' in password:
        r=await x.client.post('/auth/password-reset/confirm',content=json.dumps({'token':proof,'new_password':password,'confirm_password':password},ensure_ascii=True),headers={'Content-Type':'application/json'})
    else:r=await confirm(x,proof,new_password=password,confirm_password=password)
    if '\x00' in password or '\ud800' in password:
        assert r.status_code==422 and proof not in r.text
        assert await x.c.fetchval('SELECT consumed_at FROM public.password_reset_tokens') is None
    else:
        assert r.status_code==200,r.text
        stored=await x.c.fetchval('SELECT password_hash FROM public.users WHERE id=$1',x.user)
        assert verify_password(password,stored) and not verify_password(password.strip(),stored)


@pytest.mark.asyncio
async def test_expired_cleanup_is_bounded_previewable_and_preserves_live_jobs(recovery):
    c=recovery.connection;_,user=await seed_owner(c)
    expired=await c.fetchval("SELECT clock_timestamp()-interval '16 minutes'")
    for _ in range(3):
        mail=await job(c,user,created=expired);await token(c,user,mail)
    live=await job(c,user)
    async with service(recovery,'maintainer') as sessions:
        preview=await cleanup(sessions,batch_size=1)
        assert preview['password_recovery_jobs']==preview['password_reset_tokens']==1
        assert await c.fetchval('SELECT count(*) FROM public.password_recovery_jobs')==4
        await cleanup(sessions,apply=True,batch_size=1)
        assert await c.fetchval('SELECT count(*) FROM public.password_recovery_jobs')==3
        await cleanup(sessions,apply=True,batch_size=10)
    assert await c.fetchval('SELECT id FROM public.password_recovery_jobs')==live['id']
    assert await c.fetchval('SELECT count(*) FROM public.password_reset_tokens')==0


@pytest.mark.asyncio
async def test_successful_reset_preserves_every_original_business_value(reset_api):
    x=reset_api;id=uuid4()
    await x.c.execute("INSERT INTO public.buses_models(id,user_id,name,specs) VALUES($1,$2,'Preserved saved model',$3)",id,x.user,'{"nested":{"unchanged":[1,null,true]},"battery":350}')
    proof=await x.link();before=await database_snapshot(x.c)
    assert (await confirm(x,proof)).status_code==200
    after=await database_snapshot(x.c)
    for table,row in before['tables'].items():
        if table not in {'public.users','public.auth_sessions','public.audit_events','public.auth_attempt_counters','public.password_reset_tokens','public.password_recovery_jobs'}:
            assert after['tables'][table]==row,table


@pytest.mark.asyncio
async def test_generation_is_monotonic_and_profile_names_do_not_invalidate(recovery):
    c=recovery.connection;_,user=await seed_owner(c)
    await c.execute("UPDATE public.users SET full_name='Renamed',password_recovery_generation=999 WHERE id=$1",user)
    assert await c.fetchval('SELECT password_recovery_generation FROM public.users WHERE id=$1',user)==0
    await c.execute("UPDATE public.users SET password_hash='different',password_recovery_generation=0 WHERE id=$1",user)
    assert await c.fetchval('SELECT password_recovery_generation FROM public.users WHERE id=$1',user)==1
