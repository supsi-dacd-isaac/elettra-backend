"""Public API checks using actual restricted queue access and disposable SQL."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI,HTTPException
from sqlalchemy import select

from app.database import get_async_session
from app.core.turnstile import TurnstileVerificationError
from app.core.auth_attempts import PostgresAuthAttemptStore
from app.routers import password_recovery as api
from app.services.password_recovery import RecoveryLimiter
from app.services.security_audit import get_security_audit
from test_supervision_schema_pg import database,seed_owner
from test_password_recovery_storage_pg import recovery,service
from test_password_recovery_mail import recovery_settings


@pytest_asyncio.fixture
async def public_api(recovery):
    c=recovery.connection;agency,user=await seed_owner(c)
    email=f'{user}@example.com'
    await c.execute('UPDATE public.users SET email=$1 WHERE id=$2',email,user)
    settings=recovery_settings();captcha=SimpleNamespace(verify=AsyncMock());limits=SimpleNamespace(enforce=AsyncMock())
    audit=SimpleNamespace(rejected=AsyncMock(),recovery=AsyncMock())
    app=FastAPI();app.include_router(api.router,prefix='/auth/password-reset')
    async with service(recovery,'api') as sessions:
        async def db():
            async with sessions() as session:yield session
        app.dependency_overrides.update({get_async_session:db,api.get_recovery_settings:lambda:settings,
            api.get_recovery_limiter:lambda:limits,api.get_recovery_captcha:lambda:captcha,get_security_audit:lambda:audit})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            yield SimpleNamespace(client=client,c=c,user=user,email=email,settings=settings,captcha=captcha,limits=limits,app=app,audit=audit,db=recovery)


async def request(x,**changes):
    return await x.client.post('/auth/password-reset/request',json={'email':x.email,'captcha_token':'private-captcha-canary','language':'it',**changes},headers={'Authorization':'Bearer invalid-and-irrelevant'})


@pytest.mark.asyncio
async def test_known_unknown_uniform_durable_encrypted_enqueue_without_account_changes(public_api):
    x=public_api;before=await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)
    known=await request(x);unknown=await request(x,email='unknown@example.com')
    assert known.status_code==unknown.status_code==202 and known.json()==unknown.json()
    assert known.headers['cache-control']=='no-store' and known.headers['referrer-policy']=='no-referrer'
    rows=await x.c.fetch('SELECT * FROM public.password_recovery_jobs ORDER BY created_at')
    assert len(rows)==2 and rows[0]['user_id']==x.user and rows[1]['user_id'] is None
    assert all(len(r['payload_ciphertext'])==4112 and r['state']=='queued' for r in rows)
    assert await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)==before
    assert await x.c.fetchval('SELECT count(*) FROM public.password_reset_tokens')==0
    x.captcha.verify.assert_awaited_with('private-captcha-canary',action='password_reset_request')


@pytest.mark.asyncio
async def test_unicode_email_lookup_uses_the_same_database_case_rules_for_both_operands(public_api):
    x=public_api
    await x.c.execute("UPDATE public.users SET email='Straße@example.com' WHERE id=$1",x.user)
    r=await request(x,email='straße@example.com')
    assert r.status_code==202
    assert await x.c.fetchval('SELECT user_id FROM public.password_recovery_jobs')==x.user


@pytest.mark.asyncio
@pytest.mark.parametrize('fields',[{'email':'bad-private-email'}, {'captcha_token':''},{'language':'xx'},{'user_id':'private-user-canary'},{'captcha_token':'x'*2049}])
async def test_structural_errors_never_echo_secrets_or_enqueue(public_api,fields):
    x=public_api;r=await request(x,**fields)
    assert r.status_code==422 and r.json()['detail']['code']=='password_reset_validation'
    assert 'private-' not in r.text
    assert await x.c.fetchval('SELECT count(*) FROM public.password_recovery_jobs')==0


@pytest.mark.asyncio
@pytest.mark.parametrize('code,status',[('captcha_invalid',403),('captcha_unavailable',503)])
async def test_captcha_failure_is_closed(public_api,code,status):
    x=public_api;x.captcha.verify.side_effect=TurnstileVerificationError(code)
    r=await request(x);assert r.status_code==status
    assert await x.c.fetchval('SELECT count(*) FROM public.password_recovery_jobs')==0
    assert x.audit.rejected.await_count==1


@pytest.mark.asyncio
async def test_oversized_body_and_quota(public_api):
    x=public_api
    r=await x.client.post('/auth/password-reset/request',content=b'x'*16385)
    assert r.status_code==413
    x.limits.enforce.side_effect=HTTPException(429,'Too many requests',headers={'Retry-After':'60'})
    r=await request(x);assert r.status_code==429 and r.headers['retry-after']=='60'
    assert await x.c.fetchval('SELECT count(*) FROM public.password_recovery_jobs')==0


@pytest.mark.asyncio
async def test_commit_failure_never_acknowledges_request(public_api):
    x=public_api
    await x.c.execute("CREATE FUNCTION public.reject_recovery_insert() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'private-error-canary'; END $$; CREATE TRIGGER reject_recovery_insert BEFORE INSERT ON public.password_recovery_jobs FOR EACH ROW EXECUTE FUNCTION public.reject_recovery_insert()")
    r=await request(x);assert r.status_code==503 and 'private-error' not in r.text
    assert await x.c.fetchval('SELECT count(*) FROM public.password_recovery_jobs')==0


@pytest.mark.asyncio
async def test_shared_cooldown_across_independent_limiters(public_api):
    from starlette.requests import Request
    x=public_api
    await x.c.execute('GRANT SELECT,INSERT,UPDATE,DELETE ON public.auth_attempt_counters TO elettra_recovery_api')
    req=Request({'type':'http','client':('127.0.0.1',9000),'headers':[]})
    async with service(x.db,'api') as sessions:
        first=RecoveryLimiter(PostgresAuthAttemptStore(sessions,'distinct-test-counter-key-long-enough'),x.settings)
        second=RecoveryLimiter(PostgresAuthAttemptStore(sessions,'distinct-test-counter-key-long-enough'),x.settings)
        await first.enforce('request',req,subject=x.email)
        with pytest.raises(HTTPException) as exc:await second.enforce('request',req,subject=x.email)
        assert exc.value.status_code==429 and 1<=int(exc.value.headers['Retry-After'])<=60
