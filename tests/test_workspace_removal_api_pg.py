"""Authenticated removal and account lifecycle through the migrated API."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from app.core.config import get_cached_settings
from app.core.turnstile_config import TurnstileSettings
from app.core.workspace_removal_storage import validate_workspace_removal_storage
from app.models import Users
from app.routers import password_recovery as recovery_api
from app.services import email_verification, password_recovery, recovery_worker, verification_worker
from main import app
from test_auth_sessions_pg import headers, login, NEW_PASSWORD
from test_email_verification_mail import verification_settings
from test_email_verification_storage_pg import service as verification_service
from test_password_recovery_mail import recovery_settings
from test_password_recovery_storage_pg import service as recovery_service
from test_workspace_removal_pg import removal, active, lifecycle, database, ROOT, RUNTIME


BASE = '/api/v1/workspaces'


@pytest_asyncio.fixture
async def removal_api(removal, monkeypatch):
    x = removal
    await x.c.execute((ROOT / 'db/migrations/028_workspace_removal_api.sql').read_text())
    await x.c.execute(f'REVOKE elettra_workspace_remover FROM {RUNTIME}')
    await x.c.execute(f'GRANT elettra_recovery_api TO {RUNTIME}')
    x.verification = verification_settings()
    x.recovery = recovery_settings()
    monkeypatch.setattr(get_cached_settings(), 'email_verification', x.verification)
    monkeypatch.setattr(get_cached_settings(), 'turnstile', TurnstileSettings(
        mode='local', secret_key='1x0000000000000000000000000000000AA'))
    monkeypatch.setattr(email_verification, 'validate_password_breach', AsyncMock())
    import app.schemas.auth as password_policy
    monkeypatch.setattr(password_policy, 'validate_password_breach', AsyncMock())
    monkeypatch.setitem(app.dependency_overrides, recovery_api.get_recovery_settings, lambda: x.recovery)
    monkeypatch.setattr(recovery_api, 'AsyncSessionLocal', x.db.sessions)
    return x


async def delete(x, workspace):
    return await x.client.delete(f'{BASE}/{workspace}', headers=x.auth)


@pytest.mark.asyncio
async def test_eligibility_and_first_removal_refresh_account_without_revoking_login(removal_api):
    x = removal_api
    eligible = await x.client.get(BASE + '/removal', headers=x.auth)
    assert eligible.status_code == 200, eligible.text
    assert {row['workspace_id'] for row in eligible.json()['workspaces']} == {str(x.initial), str(x.second)}
    assert all(row['removable'] and row['reasons'] == [] for row in eligible.json()['workspaces'])
    response = await delete(x, x.initial)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [row['id'] for row in body['workspaces']] == [str(x.second)]
    assert body['account_company_id'] == str(x.other_agency)
    assert body['replacement_workspace_id'] == body['default_workspace_id'] == str(x.second)
    current = await x.client.get('/auth/me', headers=x.auth)
    assert current.status_code == 200 and current.json()['company_id'] == str(x.other_agency)
    assert (await x.client.get(BASE + '/current', headers={**x.auth, 'X-Workspace-ID': str(x.initial)})).status_code == 404
    repeated = await delete(x, x.initial)
    assert repeated.status_code == 404
    last = await delete(x, x.second)
    assert last.status_code == 409, last.text
    assert last.json()['detail']['reasons'] == ['last_workspace']
    row = (await x.client.get(BASE + '/removal', headers=x.auth)).json()['workspaces'][0]
    assert not row['removable'] and row['reasons'] == ['last_workspace']
    event = await x.c.fetchrow("SELECT * FROM public.audit_events WHERE resource_type='workspace'")
    assert event['resource_id'] == x.initial and event['resource_agency_id'] == x.agency


@pytest.mark.asyncio
async def test_resource_conflict_is_readable_and_foreign_ids_remain_private(removal_api):
    x = removal_api
    async with x.c.transaction():
        from test_workspace_removal_pg import insert_resource
        await insert_resource(x.c, x, 'buses', x.initial)
    response = await delete(x, x.initial)
    assert response.status_code == 409 and response.json()['detail']['reasons'] == ['has_resources']
    for workspace in (x.foreign, uuid4()):
        denied = await delete(x, workspace)
        assert denied.status_code == 404 and denied.json() == {'detail': 'Workspace not found'}


@pytest.mark.asyncio
async def test_two_api_removals_keep_one_company_and_one_audit_event(removal_api):
    x = removal_api
    responses = await asyncio.gather(delete(x, x.initial), delete(x, x.second))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert await x.c.fetchval('SELECT count(*) FROM public.personal_workspaces WHERE owner_user_id=$1', x.user) == 1
    assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE resource_type='workspace'") == 1


@pytest.mark.asyncio
async def test_audit_failure_rolls_back_removal_reference_and_binding(removal_api):
    x = removal_api
    await x.c.execute("""CREATE FUNCTION public.reject_workspace_audit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN IF NEW.resource_type='workspace' THEN RAISE EXCEPTION 'private-canary'; END IF; RETURN NEW; END $$;
        CREATE TRIGGER reject_workspace_audit BEFORE INSERT ON public.audit_events
        FOR EACH ROW EXECUTE FUNCTION public.reject_workspace_audit()""")
    response = await delete(x, x.initial)
    assert response.status_code == 503 and 'private-canary' not in response.text
    assert await x.c.fetchval('SELECT company_id FROM public.users WHERE id=$1', x.user) == x.agency
    assert await x.c.fetchval('SELECT reference_changes FROM public.workspace_account_security WHERE user_id=$1', x.user) == 0
    assert await x.c.fetchval('SELECT count(*) FROM public.personal_workspaces WHERE owner_user_id=$1', x.user) == 2


@pytest.mark.asyncio
async def test_missing_grants_fail_closed_and_worker_only_reads_security(removal_api):
    x = removal_api
    async with verification_service(x.db, 'worker') as (sessions, _):
        async with sessions() as session:
            await validate_workspace_removal_storage(session)
            assert not await session.scalar(text(
                "SELECT has_function_privilege(current_user,'public.ws_remove_empty_workspace(uuid,uuid)','EXECUTE')"))
    await x.c.execute('REVOKE EXECUTE ON FUNCTION public.ws_remove_empty_workspace(uuid,uuid) FROM elettra_workspace_api')
    async with x.db.sessions() as session:
        with pytest.raises(RuntimeError, match='privileges'):
            await validate_workspace_removal_storage(session)
    response = await delete(x, x.initial)
    assert response.status_code == 503 and response.json()['detail']['code'] == 'workspace_removal_unavailable'


async def enqueue_proof(x, purpose):
    async with x.db.sessions() as session:
        if purpose == 'recovery':
            await password_recovery.enqueue_request(session, x.email, 'it', x.recovery)
        else:
            user = await session.get(Users, x.user)
            await email_verification.request_link(
                session, x.verification, 'updated@example.com', 'it',
                purpose='email_change', subject=user, role=None)
            await session.commit()


async def deliver_proof(x, purpose):
    sender = AsyncMock()
    if purpose == 'recovery':
        async with recovery_service(x.db, 'worker') as sessions:
            assert await recovery_worker.process_one(sessions, x.recovery, sender=sender)
    else:
        async with verification_service(x.db, 'worker') as (sessions, _):
            assert await verification_worker.process_one(sessions, x.verification, sender=sender)
    assert sender.await_count == 1
    return sender.call_args.args[1]['token']


@pytest.mark.asyncio
@pytest.mark.parametrize('first', ['recovery', 'email_change'])
async def test_open_recovery_and_email_change_links_after_identity_update(removal_api, first):
    x = removal_api
    paths = {'recovery': '/auth/password-reset', 'email_change': '/auth/email-change'}
    bodies = {}
    for purpose, path in paths.items():
        await enqueue_proof(x, purpose)
        bodies[purpose] = {'token': await deliver_proof(x, purpose)}
        opened = await x.client.post(path + '/context', json=bodies[purpose])
        assert opened.status_code == 200

    bodies['recovery'].update(new_password=NEW_PASSWORD, confirm_password=NEW_PASSWORD, language='it')
    confirmed = await x.client.post(paths[first] + '/confirm', json=bodies[first])
    assert confirmed.status_code == 200
    other = 'email_change' if first == 'recovery' else 'recovery'
    reopened = await x.client.post(paths[other] + '/context', json={'token': bodies[other]['token']})
    assert reopened.status_code == 400
    assert (await x.client.get('/auth/me', headers=x.auth)).status_code == 401
    address = await x.c.fetchval('SELECT email FROM public.users WHERE id=$1', x.user)
    assert address == (x.email if first == 'recovery' else 'updated@example.com')


@pytest.mark.parametrize('purpose', ['recovery', 'email_change'])
@pytest.mark.parametrize('deliver_before', [True, False])
@pytest.mark.asyncio
async def test_preexisting_proofs_and_queued_mail_survive_first_company_removal(removal_api, purpose, deliver_before):
    x = removal_api
    await enqueue_proof(x, purpose)
    token = await deliver_proof(x, purpose) if deliver_before else None
    assert (await delete(x, x.initial)).status_code == 200
    if token is None:
        token = await deliver_proof(x, purpose)
    path = '/auth/password-reset' if purpose == 'recovery' else '/auth/email-change'
    context = await x.client.post(path + '/context', json={'token': token})
    assert context.status_code == 200, context.text
    body = {'token': token}
    if purpose == 'recovery':
        body.update(new_password=NEW_PASSWORD, confirm_password=NEW_PASSWORD, language='it')
    confirmed = await x.client.post(path + '/confirm', json=body)
    assert confirmed.status_code == 200, confirmed.text
    assert await x.c.fetchval('SELECT company_id FROM public.users WHERE id=$1', x.user) == x.other_agency
    assert (await x.client.get('/auth/me', headers=x.auth)).status_code == 401
    assert (await x.client.post(path + '/confirm', json=body)).status_code == 400


@pytest.mark.asyncio
async def test_admin_scope_and_invitation_stay_with_original_authority(removal_api):
    x = removal_api
    await x.c.execute("UPDATE public.users SET role='admin' WHERE id=$1", x.user)
    x.auth = headers(await login(x))
    async with x.db.sessions() as session:
        user = await session.get(Users, x.user)
        await email_verification.request_link(session, x.verification, 'invited@example.com', 'it',
            purpose='invitation', subject=user, name='Invited', agency=x.agency, role='analyst')
        await session.commit()
    assert (await delete(x, x.initial)).status_code == 200
    denied = await x.client.post('/api/v1/gtfs/gtfs-routes/',
        headers={**x.auth, 'X-Workspace-ID': str(x.second)}, json={})
    assert denied.status_code == 403
    sender = AsyncMock()
    async with verification_service(x.db, 'worker') as (sessions, _):
        assert await verification_worker.process_one(sessions, x.verification, sender=sender)
    assert sender.await_count == 1
    token = sender.call_args.args[1]['token']
    accepted = await x.client.post('/auth/invitation/confirm', json={
        'token': token, 'full_name': 'Invited', 'company_id': str(x.agency),
        'new_password': NEW_PASSWORD, 'confirm_password': NEW_PASSWORD})
    assert accepted.status_code == 200, accepted.text
    own_users = await x.client.get('/api/v1/agency/users/', headers=x.auth)
    assert own_users.status_code == 200, own_users.text
    assert x.email in {row['email'] for row in own_users.json()}
    assert 'invited@example.com' in {row['email'] for row in own_users.json()}
    assert (await x.client.get('/api/v1/agency/users/' + str(x.other_user), headers=x.auth)).status_code == 404
    # Re-adding the old catalogue company restores its workspace, preserving catalogue authority.
    restored = await x.client.post(BASE, headers=x.auth, json={'agency_id': str(x.agency)})
    assert restored.status_code == 200 and restored.json()['id'] != str(x.initial)


@pytest.mark.asyncio
async def test_role_change_after_reference_replacement_preserves_managed_account_scope(removal_api):
    x = removal_api
    assert (await delete(x, x.initial)).status_code == 200
    admin_id = uuid4()
    password_hash = await x.c.fetchval('SELECT password_hash FROM public.users WHERE id=$1', x.user)
    async with x.c.transaction():
        await x.c.execute("INSERT INTO public.users(id,company_id,email,full_name,password_hash,role)"
                          " VALUES($1,$2,'manager@example.com','Manager',$3,'admin')", admin_id, x.agency, password_hash)
        await x.c.execute("INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2)", admin_id, x.agency)
        await x.c.execute("INSERT INTO public.email_verification_accounts(user_id,email,state,recorded_at,verified_at)"
                          " SELECT $1,'manager@example.com','verified_active',stamp,stamp"
                          " FROM (SELECT clock_timestamp() AS stamp) s", admin_id)
    manager = SimpleNamespace(client=x.client, email='manager@example.com')
    credential = headers(await login(manager))
    response = await x.client.put('/api/v1/agency/users/' + str(x.user), headers=credential, json={'role': 'viewer'})
    assert response.status_code == 200, response.text
    assert await x.c.fetchval('SELECT security_agency_id FROM public.workspace_account_security WHERE user_id=$1', x.user) == x.agency
    assert (await x.client.get('/api/v1/agency/users/' + str(x.user), headers=credential)).status_code == 200
    await x.c.execute("UPDATE public.users SET role='admin',password_hash=$1 WHERE id=$2", password_hash, x.other_user)
    other_email = await x.c.fetchval("SELECT email FROM public.users WHERE id=$1", x.other_user)
    other = headers(await login(SimpleNamespace(client=x.client, email=other_email)))
    assert (await x.client.get('/api/v1/agency/users/' + str(x.user), headers=other)).status_code == 404


@pytest.mark.asyncio
async def test_partial_security_schema_never_falls_back_to_changed_account_reference(removal_api):
    x = removal_api
    await x.c.execute("UPDATE public.users SET role='admin' WHERE id=$1", x.user)
    x.auth = headers(await login(x))
    assert (await delete(x, x.initial)).status_code == 200
    await x.c.execute('DROP TABLE public.workspace_account_security CASCADE')
    response = await x.client.get('/api/v1/agency/users/', headers=x.auth)
    assert response.status_code == 503
