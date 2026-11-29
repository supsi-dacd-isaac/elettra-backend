"""Provisioning and live permission checks, using only the guarded temporary DB."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.auth import create_access_token
from app.database import get_async_session
from app.models import Users
from app.services.supervisor_provisioning import ProvisioningError, set_supervisor_role
from main import app
from test_supervision_schema_pg import database, seed_owner, RUNTIME
from test_support.auth_lifecycle import fake_audit
from app.services.security_audit import get_security_audit


@pytest.fixture(autouse=True)
def isolated_audit(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_security_audit, fake_audit)


async def activate(database):
    await database.connection.execute('UPDATE public.supervision_state SET activated_at=clock_timestamp()')


async def session_row(database, user, agency):
    return await database.connection.fetchrow(
        "INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,expires_at) "
        "VALUES($1,$2,'Original agency',clock_timestamp()+interval '2 days') RETURNING *", user, agency)


def token(user, session):
    return create_access_token({'sub': str(user), 'sid': str(session['id']), 'iat': int(session['created_at'].timestamp())})


@pytest.mark.asyncio
async def test_provisioning_is_atomic_audited_and_revokes_every_device(database):
    c = database.connection
    agency, user = await seed_owner(c)
    await activate(database)
    first, second = await session_row(database, user, agency), await session_row(database, user, agency)
    result = await set_supervisor_role(database.admin_sessions, user_id=user, role='supervisor', reason='Approved oversight')
    assert result.changed and result.revoked_sessions == 2
    assert await c.fetchval('SELECT role FROM public.users WHERE id=$1', user) == 'supervisor'
    sessions = await c.fetch('SELECT ended_at,end_reason FROM public.auth_sessions')
    assert all(s['ended_at'] is not None and s['end_reason'] == 'role_changed' for s in sessions)
    events = await c.fetch('SELECT action,owner_user_id,metadata,operation_id FROM public.audit_events')
    assert sorted(e['action'] for e in events) == ['account.role_changed', 'auth.session_revoked', 'auth.session_revoked']
    assert {e['owner_user_id'] for e in events} == {user}
    assert {e['operation_id'] for e in events} == {result.operation_id}
    role_event = next(e for e in events if e['action'] == 'account.role_changed')
    assert json.loads(role_event['metadata'])['reason'] == 'Approved oversight'
    repeated = await set_supervisor_role(database.admin_sessions, user_id=user, role='supervisor', reason='Idempotent retry')
    assert not repeated.changed
    assert await c.fetchval('SELECT count(*) FROM public.audit_events') == 3


@pytest.mark.asyncio
async def test_operator_cannot_provision_before_session_auth_activation(database):
    agency, user = await seed_owner(database.connection)
    with pytest.raises(ProvisioningError, match='step 4'):
        await set_supervisor_role(database.admin_sessions, user_id=user, role='supervisor', reason='Too early')
    assert await database.connection.fetchval('SELECT role FROM public.users WHERE id=$1', user) == 'analyst'
    assert await database.connection.fetchval('SELECT count(*) FROM public.audit_events') == 0


@pytest.mark.asyncio
async def test_application_credentials_cannot_run_operator_command(database):
    agency, user = await seed_owner(database.connection)
    await activate(database)
    with pytest.raises(ProvisioningError, match='migration owner'):
        await set_supervisor_role(database.sessions, user_id=user, role='supervisor', reason='Forbidden operator use')
    assert await database.connection.fetchval('SELECT role FROM public.users WHERE id=$1', user) == 'analyst'


@pytest.mark.asyncio
async def test_role_change_rolls_back_when_event_storage_fails(database):
    c = database.connection
    agency, user = await seed_owner(c)
    await activate(database)
    session = await session_row(database, user, agency)
    # A real uniqueness conflict at event insertion, after role/session updates.
    await c.execute("ALTER TABLE public.audit_events ADD CONSTRAINT reject_role_event CHECK (action <> 'account.role_changed')")
    with pytest.raises(IntegrityError, match='reject_role_event'):
        await set_supervisor_role(database.admin_sessions, user_id=user, role='supervisor', reason='Failure test')
    assert await c.fetchval('SELECT role FROM public.users WHERE id=$1', user) == 'analyst'
    assert await c.fetchval('SELECT ended_at FROM public.auth_sessions WHERE id=$1', session['id']) is None
    assert await c.fetchval('SELECT count(*) FROM public.audit_events') == 0


@pytest.mark.asyncio
async def test_concurrent_provisioning_records_one_transition(database):
    agency, user = await seed_owner(database.connection)
    await activate(database)
    results = await asyncio.gather(*(set_supervisor_role(database.admin_sessions, user_id=user, role='supervisor', reason='Concurrent request') for _ in range(2)))
    assert sum(r.changed for r in results) == 1
    assert await database.connection.fetchval('SELECT count(*) FROM public.audit_events') == 1


@pytest.mark.asyncio
async def test_real_http_admin_cannot_see_edit_reset_or_demote_supervisor(database, monkeypatch):
    c = database.connection
    agency, admin = await seed_owner(c)
    supervisor = uuid4()
    await c.execute("UPDATE public.users SET role='admin' WHERE id=$1", admin)
    await c.execute("INSERT INTO public.users(id,company_id,email,full_name,password_hash,role) VALUES($1,$2,'hidden@example.com','Hidden','unchanged','supervisor')", supervisor, agency)
    await activate(database)
    auth = await session_row(database, admin, agency)
    # Business-table privileges are deployment-specific, separate from audit grants.
    await c.execute(f'GRANT SELECT,UPDATE ON public.users TO {RUNTIME}')
    await c.execute(f'GRANT SELECT ON public.gtfs_agencies TO {RUNTIME}')
    async def application_db():
        async with database.sessions() as session:
            yield session
    monkeypatch.setitem(app.dependency_overrides, get_async_session, application_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', headers={'Authorization': f'Bearer {token(admin, auth)}'}) as client:
        response = await client.get('/api/v1/agency/users/')
        assert response.status_code == 200, response.text
        assert {r['id'] for r in response.json()} == {str(admin)}
        assert (await client.get(f'/api/v1/agency/users/{supervisor}')).status_code == 404
        for payload in ({'full_name': 'Intrusion'}, {'email': 'intrusion@example.com'}, {'password': 'Elettra-Unique_8Qz4!'}, {'role': 'analyst'}):
            response = await client.put(f'/api/v1/agency/users/{supervisor}', json=payload)
            assert response.status_code == 404, response.text
        response = await client.put(f'/api/v1/agency/users/{admin}', json={'role': 'supervisor'})
        assert response.status_code == 422
    row = await c.fetchrow('SELECT role,full_name,password_hash FROM public.users WHERE id=$1', supervisor)
    assert tuple(row.values()) == ('supervisor', 'Hidden', 'unchanged')


@pytest.mark.asyncio
async def test_promoted_and_demoted_account_cannot_reuse_old_tokens(database, monkeypatch):
    c = database.connection
    agency, user = await seed_owner(c)
    await activate(database)
    old = await session_row(database, user, agency)
    await c.execute(f'GRANT SELECT ON public.users,public.gtfs_agencies TO {RUNTIME}')
    async def application_db():
        async with database.sessions() as session:
            yield session
    monkeypatch.setitem(app.dependency_overrides, get_async_session, application_db)
    await set_supervisor_role(database.admin_sessions, user_id=user, role='supervisor', reason='Promotion')
    fresh = await session_row(database, user, agency)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        for credential in (token(user, old), create_access_token({'sub': str(user)})):
            assert (await client.get('/auth/me', headers={'Authorization': f'Bearer {credential}'})).status_code == 401
        assert (await client.get('/auth/me', headers={'Authorization': f'Bearer {token(user, fresh)}'})).status_code == 200
        await set_supervisor_role(database.admin_sessions, user_id=user, role='viewer', agency_id=agency, reason='Oversight completed')
        for credential in (token(user, fresh), create_access_token({'sub': str(user)})):
            assert (await client.get('/auth/me', headers={'Authorization': f'Bearer {credential}'})).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['', ' ', 'x' * 301, 'untrusted\ncontrol'])
async def test_invalid_reason_never_changes_role(database, reason):
    agency, user = await seed_owner(database.connection)
    with pytest.raises(ProvisioningError):
        await set_supervisor_role(database.admin_sessions, user_id=user, role='supervisor', reason=reason)
    assert await database.connection.fetchval('SELECT role FROM public.users WHERE id=$1', user) == 'analyst'


@pytest.mark.asyncio
async def test_promotion_serializes_with_admin_edit_and_prevents_stale_overwrite(database, monkeypatch):
    c = database.connection
    agency, admin = await seed_owner(c)
    await c.execute("UPDATE public.users SET role='admin' WHERE id=$1", admin)
    target = uuid4()
    await c.execute("INSERT INTO public.users(id,company_id,email,full_name,password_hash,role) VALUES($1,$2,'target@example.com','Original','unchanged','analyst')", target, agency)
    await activate(database)
    auth = await session_row(database, admin, agency)
    await c.execute(f'GRANT SELECT,UPDATE ON public.users TO {RUNTIME}')
    await c.execute(f'GRANT SELECT ON public.gtfs_agencies TO {RUNTIME}')
    async def application_db():
        async with database.sessions() as session:
            yield session
    monkeypatch.setitem(app.dependency_overrides, get_async_session, application_db)
    transaction = c.transaction()
    await transaction.start()
    task = None
    try:
        await c.execute("UPDATE public.users SET role='supervisor' WHERE id=$1", target)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test',
                                    headers={'Authorization': f'Bearer {token(admin, auth)}'}) as client:
            task = asyncio.create_task(client.put(f'/api/v1/agency/users/{target}', json={'full_name': 'Stale edit'}))
            for _ in range(300):
                await c.execute('SELECT pg_stat_clear_snapshot()')
                waiting = await c.fetchval("SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE usename=$1 AND wait_event_type='Lock')", RUNTIME)
                if waiting:
                    break
                await asyncio.sleep(0.01)
            assert waiting, 'Admin update did not serialize on the target account'
            await transaction.commit()
            transaction = None
            response = await asyncio.wait_for(task, 5)
            assert response.status_code == 404, response.text
    finally:
        if transaction is not None:
            await transaction.rollback()
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert await c.fetchval('SELECT full_name FROM public.users WHERE id=$1', target) == 'Original'


@pytest.mark.asyncio
@pytest.mark.parametrize('invalid', ['expired', 'foreign_user', 'missing', 'malformed_sid', 'missing_iat', 'early_iat', 'extended_expiry'])
async def test_bound_session_cannot_be_forged_extended_or_reused(database, monkeypatch, invalid):
    c = database.connection
    agency, user = await seed_owner(c)
    await activate(database)
    auth = await session_row(database, user, agency)
    data = {'sub': str(user), 'sid': str(auth['id']), 'iat': int(auth['created_at'].timestamp())}
    if invalid == 'expired':
        await c.execute("INSERT INTO public.auth_sessions(id,user_id,agency_id_at_login,agency_name_at_login,created_at,last_seen_at,expires_at) "
                        "VALUES($1,$2,$3,'Old agency',clock_timestamp()-interval '3 days',clock_timestamp()-interval '3 days',clock_timestamp()-interval '2 days')",
                        uuid4(), user, agency)
        data['sid'] = str(await c.fetchval('SELECT id FROM public.auth_sessions WHERE expires_at<clock_timestamp()'))
    elif invalid == 'foreign_user':
        other_agency, other = await seed_owner(c)
        data['sid'] = str((await session_row(database, other, other_agency))['id'])
    elif invalid == 'missing':
        data['sid'] = str(uuid4())
    elif invalid == 'malformed_sid':
        data['sid'] = 'not-a-session-uuid'
    elif invalid == 'missing_iat':
        data.pop('iat')
    elif invalid == 'early_iat':
        data['iat'] -= 60
    else:
        data['exp'] = int((auth['expires_at'] + timedelta(days=1)).timestamp())
    credential = create_access_token(data, expires_delta=timedelta(days=3) if invalid == 'extended_expiry' else None)
    await c.execute(f'GRANT SELECT ON public.users TO {RUNTIME}')
    async def application_db():
        async with database.sessions() as session:
            yield session
    monkeypatch.setitem(app.dependency_overrides, get_async_session, application_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/auth/me', headers={'Authorization': f'Bearer {credential}'})
    assert response.status_code == 401
