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
from test_workspace_api_pg import active, database, lifecycle, RUNTIME
from test_support.captcha import CAPTCHA_TEST_TOKEN


@pytest_asyncio.fixture
async def environment(active, monkeypatch):
    x = active
    cfg = verification_settings()
    await x.c.execute(f'GRANT elettra_verification_api TO {RUNTIME}')
    monkeypatch.setitem(app.dependency_overrides, api.config, lambda: cfg)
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
async def test_change_requires_password_proof_preserves_workspaces_revokes_sessions(environment):
    from test_auth_sessions_pg import PASSWORD, headers, login
    x = environment
    old = 'old@example.com'
    await x.c.execute('UPDATE public.users SET email=$2 WHERE id=$1', x.user, old)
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
