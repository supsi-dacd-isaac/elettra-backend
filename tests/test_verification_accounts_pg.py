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
