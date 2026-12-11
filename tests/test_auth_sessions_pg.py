"""Actual auth/session/audit HTTP flows on the guarded disposable database."""

import asyncio
from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
from starlette.requests import Request
from fastapi import HTTPException

from app.core.auth import create_access_token, get_password_hash, settings as jwt_settings
from app.core.auth_attempts import PostgresAuthAttemptStore, AuthRequestLimiter
from app.core.login_protection import LoginProtection
from app.core.security_audit_config import SecurityAuditSettings
from app.database import get_async_session
from app.routers import auth
from app.services.security_audit import SecurityAudit, get_security_audit
from app.services.supervisor_provisioning import activate_session_auth, set_supervisor_role
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from main import app
from test_support.captcha import CAPTCHA_TEST_TOKEN, offline_turnstile_verifier
from test_supervision_schema_pg import database, seed_owner, RUNTIME


PASSWORD = 'Elettra-Unique_8Qz4!'
NEW_PASSWORD = 'Changed-Secure_6Nz2!'
PASSWORD_HASH = get_password_hash(PASSWORD)


@pytest_asyncio.fixture
async def lifecycle(database, monkeypatch):
    c = database.connection
    agency, user = await seed_owner(c)
    await c.execute('UPDATE public.users SET password_hash=$1 WHERE id=$2', PASSWORD_HASH, user)
    email = await c.fetchval('SELECT email FROM public.users WHERE id=$1', user)
    await c.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON public.users,public.auth_attempt_counters TO {RUNTIME}')
    await c.execute(f'GRANT SELECT ON public.gtfs_agencies TO {RUNTIME}')
    await c.execute(f'GRANT SELECT ON public.buses_models,public.buses,public.depots,public.prediction_runs TO {RUNTIME}')
    activated = await activate_session_auth(database.admin_sessions)
    audit = SecurityAudit(database.sessions, SecurityAuditSettings(
        hash_key='dedicated-security-test-key-longer-than-32-chars', hash_key_version='test-v1', replica_id='test-replica', storage_timeout_seconds=5))
    async def application_db():
        async with database.sessions() as session:
            yield session
    monkeypatch.setitem(app.dependency_overrides, get_async_session, application_db)
    monkeypatch.setitem(app.dependency_overrides, get_security_audit, lambda: audit)
    monkeypatch.setitem(app.dependency_overrides, auth.get_turnstile_verifier, offline_turnstile_verifier)
    monkeypatch.setattr(auth, 'get_auth_attempt_store', lambda: PostgresAuthAttemptStore(database.sessions, jwt_settings.secret_key))
    # Override unrelated-suite failure-window/limiter seams with the real SQL
    # dependencies targeting this fixture's own database, including under CI.
    monkeypatch.setitem(app.dependency_overrides, auth.get_login_protection,
                        lambda: LoginProtection(auth.get_auth_attempt_store(), auth.settings.auth_counters, offline_turnstile_verifier()))
    monkeypatch.setitem(app.dependency_overrides, auth.get_auth_rate_limiter,
                        lambda: AuthRequestLimiter(auth.get_auth_attempt_store(), auth.settings.auth_counters))
    monkeypatch.setattr(auth, 'validate_password_breach', AsyncMock(return_value=None))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        yield SimpleNamespace(db=database, c=c, agency=agency, user=user, email=email, audit=audit,
                              client=client, activated=activated)


async def login(ctx, *, password=PASSWORD, captcha=None):
    payload = {'email': ctx.email, 'password': password}
    if captcha is not None:
        payload['captcha_token'] = captcha
    return await ctx.client.post('/auth/login', json=payload)


def headers(response):
    assert response.status_code == 200, response.text
    return {'Authorization': 'Bearer ' + response.json()['access_token']}


@pytest.mark.asyncio
async def test_actual_login_session_jwt_and_audit_are_committed_together(lifecycle):
    x = lifecycle
    response = await login(x)
    credential = headers(response)
    claims = jwt.decode(response.json()['access_token'], jwt_settings.secret_key, algorithms=[jwt_settings.algorithm])
    assert {'sub', 'sid', 'iat', 'exp'} <= claims.keys()
    session = await x.c.fetchrow('SELECT * FROM public.auth_sessions')
    assert str(session['id']) == claims['sid']
    assert claims['sub'] == str(session['user_id']) == str(x.user)
    assert claims['exp'] == int(session['expires_at'].timestamp())
    assert claims['exp'] - claims['iat'] == auth.settings.access_token_expire_minutes * 60
    event = await x.c.fetchrow("SELECT * FROM public.audit_events WHERE action='auth.login_succeeded'")
    assert event['actor_user_id'] == event['owner_user_id'] == x.user
    assert event['session_id'] == session['id']
    assert event['actor_agency_id'] == x.agency
    assert (await x.client.get('/auth/me', headers=credential)).status_code == 200
    saved = json.dumps(dict(event), default=str)
    assert response.json()['access_token'] not in saved
    assert PASSWORD not in saved


@pytest.mark.asyncio
async def test_logout_revokes_only_calling_device_and_replay_is_rejected(lifecycle):
    x = lifecycle
    first, second = headers(await login(x)), headers(await login(x))
    assert (await x.client.post('/auth/logout', headers=first)).status_code == 200
    assert (await x.client.get('/auth/me', headers=first)).status_code == 401
    assert (await x.client.post('/auth/logout', headers=first)).status_code == 401
    assert (await x.client.get('/auth/me', headers=second)).status_code == 200
    assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='auth.logout'") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['name', 'email', 'password', 'delete'])
async def test_account_changes_and_all_device_revocation(lifecycle, change):
    x = lifecycle
    first, second = headers(await login(x)), headers(await login(x))
    if change == 'name':
        response = await x.client.put('/auth/me', headers=first, json={'full_name': 'Changed name'})
    elif change == 'email':
        response = await x.client.put('/auth/me', headers=first, json={'email': 'changed@example.com'})
    elif change == 'password':
        response = await x.client.put('/auth/me/password', headers=first, json={'current_password': PASSWORD, 'new_password': NEW_PASSWORD})
    else:
        response = await x.client.delete('/auth/me', headers=first)
    assert response.status_code in ({422} if change == 'email' else {200, 204}), response.text
    expected = 200 if change in {'name', 'email'} else 401
    if change == 'email':
        assert await x.c.fetchval('SELECT email FROM public.users WHERE id=$1', x.user) == x.email
    for credential in (first, second):
        assert (await x.client.get('/auth/me', headers=credential)).status_code == expected
    if change == 'password':
        assert (await login(x)).status_code == 401
        assert (await login(x, password=NEW_PASSWORD)).status_code == 200
    if change == 'delete':
        assert await x.c.fetchval('SELECT count(*) FROM public.users WHERE id=$1', x.user) == 0
        assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='account.deleted' AND owner_user_id=$1", x.user) == 1
    serialized = str(await x.c.fetch('SELECT * FROM public.audit_events'))
    assert PASSWORD not in serialized and NEW_PASSWORD not in serialized


@pytest.mark.asyncio
async def test_audit_failure_rolls_back_session_and_failure_clear_but_preserves_request_budget(lifecycle):
    x = lifecycle
    for _ in range(2):
        assert (await login(x, password='wrong')).status_code == 401
    await x.c.execute("ALTER TABLE public.audit_events ADD CONSTRAINT no_login_success CHECK(action <> 'auth.login_succeeded')")
    response = await login(x)
    assert response.status_code == 503 and 'access_token' not in response.text
    assert await x.c.fetchval('SELECT count(*) FROM public.auth_sessions') == 0
    assert await auth.get_auth_attempt_store().count_login_failures(x.email) == 2
    assert x.audit.failed
    await x.c.execute('ALTER TABLE public.audit_events DROP CONSTRAINT no_login_success')
    assert (await login(x)).status_code == 200
    assert not x.audit.failed


@pytest.mark.asyncio
async def test_anonymous_failure_is_pseudonymous_sampled_and_survives_rejection(lifecycle):
    x = lifecycle
    for _ in range(3):
        assert (await login(x, password='wrong-password-canary')).status_code == 401
    denied = await login(x)
    assert denied.status_code == 403
    assert (await login(x, captcha=CAPTCHA_TEST_TOKEN)).status_code == 200
    rows = await x.c.fetch("SELECT * FROM public.audit_events WHERE category='security'")
    assert len([r for r in rows if r['action'] == 'auth.login_failed']) == 1
    assert {r['action'] for r in rows} == {'auth.login_failed', 'auth.captcha_rejected'}
    for row in rows:
        assert row['actor_kind'] == 'anonymous' and row['actor_user_id'] is None and row['owner_user_id'] is None
        assert row['actor_agency_id'] is None
        assert len(row['subject_hash']) == len(row['ip_hash']) == 64
        assert row['hash_key_version'] == 'test-v1'
    saved = str(rows)
    assert x.email not in saved and 'wrong-password-canary' not in saved and CAPTCHA_TEST_TOKEN not in saved


@pytest.mark.asyncio
async def test_rejection_storage_failure_preserves_401_and_marks_audit_unhealthy(lifecycle, monkeypatch):
    x = lifecycle
    monkeypatch.setattr(x.audit.store, 'consume_limits', AsyncMock(side_effect=asyncio.TimeoutError))
    response = await login(x, password='wrong')
    assert response.status_code == 401
    assert x.audit.failed and x.audit.failures == 1
    assert await auth.get_auth_attempt_store().count_login_failures(x.email) == 1


@pytest.mark.asyncio
async def test_sampling_bounds_concurrent_rejections_and_hash_domains_differ(lifecycle):
    x = lifecycle
    semaphore = asyncio.Semaphore(4)
    async def record(index):
        async with semaphore:
            request = Request({'type': 'http', 'method': 'POST', 'path': '/auth/login', 'headers': [], 'client': ('192.0.2.1', 1)})
            await x.audit.rejected(request, HTTPException(401), endpoint='login', subject=f'unknown-{index}@example.com')
    await asyncio.gather(*(record(i) for i in range(80)))
    count = await x.c.fetchval('SELECT count(*) FROM public.audit_events')
    assert 0 < count <= 60
    assert x.audit.sampled >= 20
    assert not x.audit.failed
    assert x.audit.pseudonym('ip', 'same') != x.audit.pseudonym('subject', 'same')


@pytest.mark.asyncio
async def test_last_seen_is_throttled_and_uses_database_time(lifecycle):
    x = lifecycle
    row = await x.c.fetchrow("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,created_at,last_seen_at,expires_at) "
                            "VALUES($1,$2,'Original agency',clock_timestamp()-interval '2 minutes',clock_timestamp()-interval '2 minutes',clock_timestamp()+interval '1 hour') RETURNING *", x.user, x.agency)
    credential = create_access_token({'sub': str(x.user), 'sid': str(row['id']), 'iat': int(row['created_at'].timestamp()),
                                      'exp': int(row['expires_at'].timestamp())})
    h = {'Authorization': f'Bearer {credential}'}
    assert (await x.client.get('/auth/me', headers=h)).status_code == 200
    seen = await x.c.fetchval('SELECT last_seen_at FROM public.auth_sessions WHERE id=$1', row['id'])
    assert seen > row['last_seen_at'] + timedelta(seconds=90)
    for _ in range(3):
        assert (await x.client.get('/auth/me', headers=h)).status_code == 200
    assert await x.c.fetchval('SELECT last_seen_at FROM public.auth_sessions WHERE id=$1', row['id']) == seen


@pytest.mark.asyncio
@pytest.mark.parametrize('global_scope',[False,True])
async def test_password_change_serializes_with_concurrent_login(lifecycle, monkeypatch,global_scope):
    x = lifecycle
    if global_scope:
        await x.c.execute("UPDATE public.users SET role='supervisor',company_id=NULL WHERE id=$1",x.user)
    credential = headers(await login(x))
    original = auth.authenticate_user
    acquired, release = asyncio.Event(), asyncio.Event()
    async def paused(*args):
        user = await original(*args)
        acquired.set()
        await release.wait()
        return user
    monkeypatch.setattr(auth, 'authenticate_user', paused)
    pending_login = asyncio.create_task(login(x))
    await asyncio.wait_for(acquired.wait(), 5)
    password_change = asyncio.create_task(x.client.put('/auth/me/password', headers=credential,
                                                      json={'current_password': PASSWORD, 'new_password': NEW_PASSWORD}))
    await asyncio.sleep(0.05)
    release.set()
    try:
        response, changed = await asyncio.wait_for(asyncio.gather(pending_login, password_change), 10)
        assert response.status_code == changed.status_code == 200
        assert (await x.client.get('/auth/me', headers=headers(response))).status_code == 401
    finally:
        release.set()
        for task in (pending_login, password_change):
            if not task.done(): task.cancel()
        await asyncio.gather(pending_login, password_change, return_exceptions=True)


@pytest.mark.asyncio
async def test_supervisor_can_login_after_provisioning_and_legacy_tokens_stay_invalid(lifecycle):
    x = lifecycle
    await set_supervisor_role(x.db.admin_sessions, user_id=x.user, role='supervisor', reason='Session rollout test')
    response = await login(x)
    assert (await x.client.get('/auth/me', headers=headers(response))).json()['role'] == 'supervisor'
    legacy = create_access_token({'sub': str(x.user)})
    assert (await x.client.get('/auth/me', headers={'Authorization': f'Bearer {legacy}'})).status_code == 401


@pytest.mark.asyncio
async def test_admin_role_change_revokes_target_sessions_and_records_real_actor(lifecycle):
    x = lifecycle
    target_credentials = headers(await login(x))
    agency, admin = await seed_owner(x.c)
    # Associate the administrator with the target's agency, preserving normal scope.
    await x.c.execute("UPDATE public.users SET company_id=$1,role='admin',password_hash=$2 WHERE id=$3", x.agency, PASSWORD_HASH, admin)
    admin_email = await x.c.fetchval('SELECT email FROM public.users WHERE id=$1', admin)
    admin_response = await x.client.post('/auth/login', json={'email': admin_email, 'password': PASSWORD})
    response = await x.client.put(f'/api/v1/agency/users/{x.user}', headers=headers(admin_response), json={'role': 'viewer'})
    assert response.status_code == 200, response.text
    assert (await x.client.get('/auth/me', headers=target_credentials)).status_code == 401
    event = await x.c.fetchrow("SELECT * FROM public.audit_events WHERE action='account.role_changed'")
    assert event['actor_user_id'] == admin and event['owner_user_id'] == x.user


@pytest.mark.asyncio
async def test_activation_is_repeatable_but_never_moves_coverage_start(database):
    first = await activate_session_auth(database.admin_sessions)
    assert await activate_session_auth(database.admin_sessions) == first


@pytest.mark.asyncio
@pytest.mark.parametrize('global_scope',[False,True])
async def test_permission_rejection_does_not_starve_a_single_connection_pool(lifecycle, monkeypatch,global_scope):
    x = lifecycle
    await set_supervisor_role(x.db.admin_sessions, user_id=x.user, role='supervisor', reason='Pool regression')
    if not global_scope:
        # Exercise the still-supported expansion-era affiliated supervisor too.
        await x.c.execute('UPDATE public.users SET company_id=$1 WHERE id=$2',x.agency,x.user)
    credential = headers(await login(x))
    engine = create_async_engine(x.db.sessions.kw['bind'].url, pool_size=1, max_overflow=0, pool_timeout=5)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    audit = SecurityAudit(sessions, x.audit.settings)
    async def application_db():
        async with sessions() as session:
            yield session
    monkeypatch.setitem(app.dependency_overrides, get_async_session, application_db)
    monkeypatch.setitem(app.dependency_overrides, get_security_audit, lambda: audit)
    try:
        responses = await asyncio.wait_for(asyncio.gather(*(
            x.client.get('/api/v1/user/shifts/', headers=credential) for _ in range(8))), 15)
        assert all(r.status_code == 403 for r in responses)
        assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='auth.authorization_denied'") == 8
        assert not audit.failed
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_rate_limit_event_records_the_exhausted_dimension(lifecycle):
    x = lifecycle
    response = None
    for _ in range(11):
        response = await login(x, password='wrong')
    assert response.status_code == 429
    metadata = await x.c.fetchval("SELECT metadata FROM public.audit_events WHERE action='auth.rate_limited'")
    assert json.loads(metadata)['dimension'] == 'pair'
