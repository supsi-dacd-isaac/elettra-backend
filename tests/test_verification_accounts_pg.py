import asyncio
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from app.routers import email_verification as api
from app.services import email_verification as service
from app.services.verification_worker import process_one
from main import app
from test_auth_sessions_pg import NEW_PASSWORD
from test_email_verification_mail import verification_settings
from test_email_verification_storage_pg import service as mail_session
from test_workspace_api_pg import active, database, lifecycle, RUNTIME, ROOT
from test_support.captcha import CAPTCHA_TEST_TOKEN, CAPTCHA_TEST_SECRET
from app.core.config import get_cached_settings
from app.core.turnstile_config import TurnstileSettings


@pytest_asyncio.fixture
async def environment(active, monkeypatch):
    x = active
    cfg = verification_settings()
    await x.c.execute((ROOT/"db/migrations/023_workspace_account_transition.sql").read_text())
    await x.c.execute((ROOT/"db/migrations/024_workspace_historical_access.sql").read_text())
    await x.c.execute(f'GRANT elettra_verification_api TO {RUNTIME}')
    monkeypatch.setattr(get_cached_settings(), 'email_verification', cfg)
    monkeypatch.setattr(get_cached_settings(), 'turnstile', TurnstileSettings(mode='local',secret_key=CAPTCHA_TEST_SECRET))
    monkeypatch.setattr(service, 'validate_password_breach', AsyncMock(return_value=None))
    x.cfg = cfg
    x.form = dict(full_name='Proposed', company_id=str(x.agency), email='prospect@example.com',
                  language='it', captcha_token=CAPTCHA_TEST_TOKEN)
    return x


async def deliver(x):
    send = AsyncMock()
    async with mail_session(x.db, 'worker') as (sessions, _):
        assert await process_one(sessions, x.cfg, sender=send)
    return send.call_args.args[1]['token']


@pytest.mark.asyncio
async def test_pending_scanner_context_atomic_confirmation_and_replay(environment):
    x = environment
    async def post(path, body):
        return await x.client.post('/auth/' + path, json=body)
    bad = await post('register', {**x.form, 'password': NEW_PASSWORD})
    assert bad.status_code == 422 and NEW_PASSWORD not in bad.text
    result = await post('register', x.form)
    assert result.status_code == 202, result.text
    assert result.json() == {'status': 'accepted'}
    assert not await x.c.fetchval('SELECT id FROM public.users WHERE email=$1', x.form['email'])
    token = await deliver(x)
    path = 'email-verification/'
    for _ in range(2):
        check = await post(path + 'context', {'token': token})
        assert check.status_code == 200, check.text
        assert check.json()['email'] == x.form['email']
        assert check.headers['cache-control'] == 'no-store'
    body = dict(token=token, full_name='Reviewed', company_id=str(x.other_agency),
                new_password=NEW_PASSWORD, confirm_password=NEW_PASSWORD)
    bad = await post(path + 'confirm', {**body, 'confirm_password':'wrong'})
    assert bad.status_code == 422 and NEW_PASSWORD not in bad.text
    a, b = await asyncio.gather(post(path + 'confirm', body), post(path + 'confirm', body))
    assert sorted([a.status_code, b.status_code]) == [200, 400], (a.text, b.text)
    rows = await x.c.fetch("""SELECT u.full_name,u.role,w.agency_id,a.state FROM public.users u
        JOIN public.personal_workspaces w ON w.owner_user_id=u.id
        JOIN public.email_verification_accounts a ON a.user_id=u.id WHERE u.email=$1""", x.form['email'])
    assert [tuple(r) for r in rows] == [('Reviewed','analyst',x.other_agency,'verified_active')]
    assert (await post(path+'context', {'token':token})).status_code == 429
    receipt = await post('register', x.form)
    assert receipt.status_code == 202 and receipt.json() == result.json()
    assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='auth.verification_requested'") == 2
    assert await x.c.fetchval('SELECT count(*) FROM public.email_verification_jobs WHERE request_id IS NULL') == 1


@pytest.mark.asyncio
async def test_resend_keeps_original_expiry_and_enforces_cooldown(environment):
    x = environment
    assert (await x.client.post('/auth/register', json=x.form)).status_code == 202
    body = {k:x.form[k] for k in ('email','captcha_token','language')}
    path = '/auth/email-verification/resend'
    response = await x.client.post(path, json=body)
    assert response.status_code == 202, response.text
    rows = await x.c.fetch('SELECT request_id,expires_at FROM public.email_verification_jobs ORDER BY created_at')
    assert len(rows) == 2 and rows[0] == rows[1]
    response = await x.client.post(path, json=body)
    assert response.status_code == 429 and int(response.headers['Retry-After']) <= 60


@pytest.mark.asyncio
@pytest.mark.parametrize('old', ['old@example.com', 'historical-login'])
async def test_change_requires_password_proof_preserves_workspaces_revokes_sessions(environment, old):
    from test_auth_sessions_pg import PASSWORD, headers, login
    x = environment
    await x.c.execute('UPDATE public.users SET email=$2 WHERE id=$1', x.user, old)
    await x.c.execute("UPDATE public.email_verification_accounts SET email=$2,state='verified_active',verified_at=clock_timestamp(),recorded_at=clock_timestamp() WHERE user_id=$1",x.user,old)
    x.email = old
    auth = headers(await login(x))
    body = {'email':'replacement@example.com', 'current_password':PASSWORD}
    assert (await x.client.put('/auth/me',headers=auth,json={'email':body['email']})).status_code == 422
    assert (await x.client.post('/auth/email-change/request',headers=auth,json=body)).status_code == 202
    token = await deliver(x)
    assert (await x.client.post('/auth/email-verification/context',json={'token':token})).status_code == 400
    assert (await x.client.get('/auth/me',headers=auth)).json()['email'] == old
    response = await x.client.post('/auth/email-change/confirm',json={'token':token})
    assert response.status_code == 200, response.text
    assert (await x.client.get('/auth/me',headers=auth)).status_code == 401
    assert await x.c.fetchval('SELECT email FROM public.users WHERE id=$1',x.user) == body['email']
    assert await x.c.fetchval('SELECT owner_user_id FROM public.personal_workspaces WHERE id=$1',x.initial) == x.user
    assert await x.c.fetchval("SELECT count(*) FROM public.email_verification_jobs WHERE delivery_kind='email_changed_notice'") == 1
    send = AsyncMock()
    async with mail_session(x.db, 'worker') as (sessions, _):
        assert await process_one(sessions, x.cfg, sender=send)
    if old == 'historical-login':
        send.assert_not_awaited()
        assert await x.c.fetchval("SELECT state FROM public.email_verification_jobs WHERE delivery_kind='email_changed_notice'") == 'discarded'
    else:
        assert send.await_args.args[1]['email'] == old


@pytest.mark.asyncio
async def test_invitation_revalidates_explicit_admin_scope_at_acceptance(environment):
    from test_auth_sessions_pg import headers, login
    x = environment
    await x.c.execute("UPDATE public.users SET role='admin' WHERE id=$1",x.user)
    auth = headers(await login(x))
    body = dict(email='invitee@example.com',full_name='Invitee',role='viewer',company_id=str(x.other_agency))
    url = '/api/v1/agency/users/'
    assert (await x.client.post(url,headers=auth,json=body)).status_code == 403
    body['company_id'] = str(x.agency)
    receipt = await x.client.post(url,headers=auth,json=body)
    assert receipt.status_code == 202, receipt.text
    token = await deliver(x)
    assert (await x.client.post('/auth/invitation/context',json={'token':token})).status_code == 200
    await x.c.execute("UPDATE public.users SET role='analyst' WHERE id=$1",x.user)
    response = await x.client.post('/auth/invitation/confirm',json=dict(token=token,full_name='Invitee',
        company_id=str(x.agency),new_password=NEW_PASSWORD,confirm_password=NEW_PASSWORD))
    assert response.status_code == 400
    assert not await x.c.fetchval('SELECT id FROM public.users WHERE email=$1',body['email'])


@pytest.mark.asyncio
async def test_historical_unicode_address_keeps_its_identity(environment):
    from test_auth_sessions_pg import login

    x = environment
    historical = 'Straße@Example.com'
    x.email = 'strasse@example.com'
    await x.c.execute('UPDATE public.users SET email=$2 WHERE id=$1', x.user, historical)
    await x.c.execute("UPDATE public.email_verification_accounts SET state='verified_active', email=$2, verified_at=clock_timestamp(), recorded_at=clock_timestamp() WHERE user_id=$1", x.user, historical)
    assert (await login(x)).status_code == 200
    assert (await x.client.post('/auth/register', json={**x.form, 'email': x.email})).status_code == 202
    assert await x.c.fetchval('SELECT count(*) FROM public.email_verification_requests') == 0


@pytest.mark.asyncio
async def test_password_policy_applies_at_mailbox_completion(environment, monkeypatch):
    x = environment
    assert (await x.client.post('/auth/register', json=x.form)).status_code == 202
    token = await deliver(x)
    for password in ('weak-password', NEW_PASSWORD):
        monkeypatch.setattr(service, 'validate_password_breach', AsyncMock(side_effect=ValueError('known breach')))
        response = await x.client.post('/auth/email-verification/confirm', json=dict(
            token=token, full_name='Account', company_id=str(x.agency), new_password=password, confirm_password=password))
        assert response.status_code == 422
        assert password not in response.text and token not in response.text
    assert not await x.c.fetchval('SELECT consumed_at FROM public.email_verification_tokens')


@pytest.mark.asyncio
async def test_invited_recipient_can_complete_during_request_pause(environment):
    from test_auth_sessions_pg import headers, login

    x = environment
    await x.c.execute("UPDATE public.users SET role='admin' WHERE id=$1", x.user)
    invitation = dict(email='recipient@example.com', full_name='Recipient', role='viewer', company_id=str(x.agency))
    admin = headers(await login(x))
    assert (await x.client.post('/api/v1/agency/users/', headers=admin, json=invitation)).status_code == 202
    proof = await deliver(x)
    x.cfg.accept_requests = False
    flags = await x.client.get('/auth/email-verification/config')
    assert flags.json() == dict(registration_enabled=False, resend_enabled=False, confirmation_enabled=True)
    assert (await x.client.post('/auth/register', json=x.form)).status_code == 503
    form = dict(token=proof, full_name='Reviewed', company_id=str(x.other_agency),
                new_password=NEW_PASSWORD, confirm_password=NEW_PASSWORD)
    assert (await x.client.post('/auth/invitation/confirm', json=form)).status_code == 422
    form['company_id'] = str(x.agency)
    assert (await x.client.post('/auth/invitation/confirm', json=form)).status_code == 200
    account = await x.c.fetchrow("""SELECT u.role, w.agency_id, w.id FROM public.users u
        JOIN public.personal_workspaces w ON w.owner_user_id=u.id WHERE u.email=$1""", invitation['email'])
    assert account['role'] == 'viewer' and account['agency_id'] == x.agency and account['id'] != x.initial


@pytest.mark.asyncio
@pytest.mark.parametrize('authenticated,correct_password,expected', [
    (False, True, 401), (True, False, 403), (True, True, 409),
])
async def test_email_change_conflict_requires_reauthentication(environment, authenticated, correct_password, expected):
    from test_auth_sessions_pg import PASSWORD
    x = environment
    await x.c.execute('UPDATE public.users SET email=$1 WHERE id=$2', 'AlreadyUsed@example.com', x.other_user)
    response = await x.client.post('/auth/email-change/request', headers=x.auth if authenticated else {},
        json={'email':'alreadyused@example.com','current_password':PASSWORD if correct_password else 'wrong'})
    assert response.status_code == expected
    if authenticated:
        assert response.headers['X-Email-Change-Attempts-Remaining'] == '3'
    else:
        assert 'X-Email-Change-Attempts-Remaining' not in response.headers
    if expected == 409:
        assert response.json()['detail'] == {'code':'email_verification_address_in_use'}
    else:
        assert 'address_in_use' not in response.text
    assert await x.c.fetchval('SELECT count(*) FROM public.email_verification_jobs') == 0
    assert await x.c.fetchval('SELECT count(*) FROM public.email_verification_requests') == 0


@pytest.mark.asyncio
async def test_four_email_changes_in_one_hour(environment):
    from test_auth_sessions_pg import PASSWORD
    x = environment
    path = '/auth/email-change/request'
    count = 'X-Email-Change-Attempts-Remaining'
    body = {'email': 'new-address@example.org', 'current_password': PASSWORD}
    for remaining in (3, 2, 1, 0):
        response = await x.client.post(path, headers=x.auth, json=body)
        assert response.status_code == 202
        assert response.headers[count] == str(remaining)
    origin = get_cached_settings().allowed_origins[0]
    response = await x.client.post(path, headers={**x.auth, 'Origin': origin},
                                   json={**body, 'email':'another@example.org'})
    assert response.status_code == 429 and response.headers[count] == '0'
    assert response.headers['Access-Control-Allow-Origin'] == origin
    exposed = {name.strip().lower() for name in response.headers['Access-Control-Expose-Headers'].split(',')}
    assert {'retry-after', count.lower()} <= exposed
    assert 0 < int(response.headers['Retry-After']) <= 3600
    assert await x.c.fetchval('SELECT count(*) FROM public.email_verification_jobs') == 4
    # Move only this account's four test attempts beyond the sliding window.
    store = api.auth.get_auth_attempt_store()
    key = store._key('email_change', 'account', str(x.user), 3600)
    await x.c.execute("""UPDATE public.auth_attempt_counters SET
        events=ARRAY(SELECT t - interval '1 hour' FROM unnest(events) t),
        expires_at=expires_at - interval '1 hour' WHERE key_hash=$1""", key)
    response = await x.client.post(path, headers=x.auth, json={**body, 'email':'another@example.org'})
    assert response.status_code == 202 and response.headers[count] == '3'


@pytest.mark.asyncio
async def test_occupied_address_uses_only_the_request_budget(environment):
    from test_auth_sessions_pg import PASSWORD
    x = environment
    email = 'occupied@example.org'
    await x.c.execute('UPDATE public.users SET email=$1 WHERE id=$2', email, x.other_user)
    body = {'email':email, 'current_password':PASSWORD}
    for remaining in (3, 2, 1, 0):
        response = await x.client.post('/auth/email-change/request', headers=x.auth, json=body)
        assert response.status_code == 409
        assert response.headers['X-Email-Change-Attempts-Remaining'] == str(remaining)
    store = api.auth.get_auth_attempt_store()
    key = store._key('verification_delivery', 'account', email, 3600)
    assert not await x.c.fetchval('SELECT 1 FROM public.auth_attempt_counters WHERE key_hash=$1', key)


@pytest.mark.asyncio
async def test_parallel_email_changes_count_password_failures_atomically(environment):
    x = environment
    async def attempt():
        response = await x.client.post('/auth/email-change/request', headers=x.auth,
            json={'email':'new-address@example.org','current_password':'wrong'})
        return response.status_code, int(response.headers['X-Email-Change-Attempts-Remaining'])
    assert sorted(await asyncio.gather(*(attempt() for _ in range(5)))) == [
        (403, 0), (403, 1), (403, 2), (403, 3), (429, 0)]
