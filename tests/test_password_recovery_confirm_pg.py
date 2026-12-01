import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from app.core.auth import verify_password
from app.core.security_audit_config import SecurityAuditSettings
from app.services.security_audit import SecurityAudit,get_security_audit
from app.services.recovery_worker import process_one
from test_supervision_schema_pg import database,RUNTIME
from test_password_recovery_storage_pg import recovery,service
from test_password_recovery_api_pg import public_api,request

PASSWORD='Changed-Secure_6Nz2!'


@pytest_asyncio.fixture
async def reset_api(public_api,monkeypatch):
    import app.schemas.auth as policies
    x=public_api
    await x.c.execute('GRANT elettra_audit_writer TO elettra_recovery_test_api; GRANT SELECT ON public.users,public.gtfs_agencies TO elettra_recovery_test_api')
    await x.c.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON public.auth_attempt_counters TO {RUNTIME}')
    audit=SecurityAudit(x.db.sessions,SecurityAuditSettings(hash_key='separate-recovery-test-audit-key-32characters',hash_key_version='test-v1',replica_id='test',storage_timeout_seconds=5))
    x.app.dependency_overrides[get_security_audit]=lambda:audit
    monkeypatch.setattr(policies,'validate_password_breach',AsyncMock())
    x.sender=AsyncMock()
    async def link():
        assert (await request(x)).status_code==202
        async with service(x.db,'worker') as sessions:await process_one(sessions,x.settings,sender=x.sender)
        return x.sender.call_args.args[1]['token']
    x.link=link
    yield x


async def confirm(x,token,**changes):
    return await x.client.post('/auth/password-reset/confirm',json={'token':token,'new_password':PASSWORD,'confirm_password':PASSWORD,'language':'it',**changes})


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['admin','analyst','viewer','supervisor'])
async def test_atomic_reset_for_all_roles_revokes_sessions_and_siblings_without_changing_identity(reset_api,role):
    x=reset_api
    await x.c.execute("UPDATE public.users SET role=$1,company_id=CASE WHEN $1='supervisor' THEN NULL ELSE company_id END WHERE id=$2",role,x.user)
    before=await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)
    for _ in range(2):
        await x.c.execute("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,role_at_login,expires_at) SELECT id,company_id,CASE WHEN company_id IS NULL THEN NULL ELSE 'Original agency' END,role,clock_timestamp()+interval '1 hour' FROM public.users WHERE id=$1",x.user)
    first=await x.link();second=await x.link()
    assert (await request(x)).status_code==202  # pending, unprepared sibling
    r=await confirm(x,first);assert r.status_code==200,r.text
    after=dict(await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user))
    assert verify_password(PASSWORD,after.pop('password_hash'))
    assert after.pop('password_recovery_generation')==before['password_recovery_generation']+1
    assert after=={k:v for k,v in dict(before).items() if k not in {'password_hash','password_recovery_generation'}}
    assert await x.c.fetchval("SELECT count(*) FROM public.auth_sessions WHERE ended_at IS NOT NULL AND end_reason='password_changed'")==2
    assert await x.c.fetchval('SELECT count(*) FROM public.password_reset_tokens WHERE consumed_at IS NOT NULL')==1
    assert await x.c.fetchval('SELECT count(*) FROM public.password_reset_tokens WHERE invalidated_at IS NOT NULL')==1
    assert await x.c.fetchval("SELECT count(*) FROM public.password_recovery_jobs WHERE purpose='reset_link' AND completed_at IS NULL")==0
    assert await x.c.fetchval("SELECT count(*) FROM public.password_recovery_jobs WHERE purpose='password_changed_notice' AND state='queued'")==1
    events=await x.c.fetch("SELECT * FROM public.audit_events WHERE action IN ('account.password_changed','auth.session_revoked')")
    assert len(events)==3 and all(e['actor_kind']=='anonymous' and e['actor_user_id'] is None and e['owner_user_id']==x.user for e in events)
    assert all(secret not in json.dumps([dict(e) for e in events],default=str) for secret in [first,second,PASSWORD])
    assert (await confirm(x,first)).status_code==(await confirm(x,second)).status_code==400


@pytest.mark.asyncio
@pytest.mark.parametrize('fields,reason',[
    ({'confirm_password':'different'},'password_mismatch'),
    ({'new_password':'weak','confirm_password':'weak'},'password_policy'),
    ({'new_password':'Äz9Q'*15,'confirm_password':'Äz9Q'*15},'password_too_long'),
])
async def test_invalid_password_does_not_spend_link(reset_api,fields,reason):
    x=reset_api;token=await x.link();r=await confirm(x,token,**fields)
    assert r.status_code==422 and r.json()['detail']['reason']==reason
    assert token not in r.text and PASSWORD not in r.text
    assert await x.c.fetchval('SELECT consumed_at FROM public.password_reset_tokens') is None
    assert (await confirm(x,token)).status_code==200


@pytest.mark.asyncio
@pytest.mark.parametrize('field,value',[('password_hash','temporary-hash'),('email','temporary@example.com'),('role','viewer')])
async def test_credential_change_and_reversion_never_resurrect_a_link(reset_api,field,value):
    x=reset_api;token=await x.link()
    original=await x.c.fetchval(f'SELECT {field} FROM public.users WHERE id=$1',x.user)
    await x.c.execute(f'UPDATE public.users SET {field}=$1 WHERE id=$2',value,x.user)
    await x.c.execute(f'UPDATE public.users SET {field}=$1 WHERE id=$2',original,x.user)
    r=await confirm(x,token);assert r.status_code==400


@pytest.mark.asyncio
@pytest.mark.parametrize('same_proof',[True,False])
async def test_two_concurrent_confirmations_have_exactly_one_success(reset_api,same_proof):
    x=reset_api;token=await x.link();other=token if same_proof else await x.link()
    responses=await asyncio.gather(confirm(x,token),confirm(x,other))
    assert sorted(r.status_code for r in responses)==[200,400]


@pytest.mark.asyncio
async def test_notification_failure_rolls_back_password_proof_and_audit(reset_api):
    x=reset_api;token=await x.link();before=await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)
    await x.c.execute("CREATE FUNCTION public.reject_notice() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.purpose='password_changed_notice' THEN RAISE EXCEPTION 'private-notice-canary'; END IF; RETURN NEW; END $$; CREATE TRIGGER reject_notice BEFORE INSERT ON public.password_recovery_jobs FOR EACH ROW EXECUTE FUNCTION public.reject_notice()")
    r=await confirm(x,token);assert r.status_code==503 and 'canary' not in r.text
    assert await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)==before
    assert await x.c.fetchval('SELECT consumed_at FROM public.password_reset_tokens') is None
    assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='account.password_changed'")==0


@pytest.mark.asyncio
async def test_account_audit_failure_is_generic_and_rolls_back_every_change(reset_api):
    x=reset_api;token=await x.link();before=await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)
    await x.c.execute("CREATE FUNCTION public.reject_reset_audit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.action='account.password_changed' THEN RAISE EXCEPTION 'private-audit-canary'; END IF; RETURN NEW; END $$; CREATE TRIGGER reject_reset_audit BEFORE INSERT ON public.audit_events FOR EACH ROW EXECUTE FUNCTION public.reject_reset_audit()")
    r=await confirm(x,token)
    assert r.status_code==503 and r.json()['detail']['code']=='password_reset_unavailable' and 'canary' not in r.text
    assert await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)==before
    assert await x.c.fetchval('SELECT consumed_at FROM public.password_reset_tokens') is None
    assert await x.c.fetchval("SELECT count(*) FROM public.password_recovery_jobs WHERE purpose='password_changed_notice'")==0
