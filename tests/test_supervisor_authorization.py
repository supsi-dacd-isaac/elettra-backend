"""Offline HTTP authorization against every registered authenticated route."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException
import httpx
import pytest

from app.core.auth import create_access_token, get_current_user, require_admin, require_analyst, require_role, require_supervisor
from app.core.supervisor_permissions import SUPERVISOR_ROUTES
from app.database import get_async_session
from app.models import Users
from main import app
from test_support.auth_lifecycle import fake_audit
from app.services.security_audit import get_security_audit


@pytest.fixture(autouse=True)
def isolated_audit(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_security_audit, fake_audit)


def authenticated_routes():
    def has_auth(dependency):
        return getattr(dependency.call, '__name__', '') == 'verify_jwt_token' or any(has_auth(d) for d in dependency.dependencies)
    return [(method, route.path) for route in app.routes if hasattr(route, 'dependant') and has_auth(route.dependant)
            for method in sorted(route.methods)]


class AuthOnlyDatabase:
    def __init__(self, role='supervisor', *, bound=True, global_scope=False):
        self.info = {}
        self.now = datetime.now(timezone.utc)
        self.user = Users(id=uuid4(), company_id=None if global_scope else uuid4(), email='supervisor@example.com',
                          full_name='Supervisor', password_hash='never-return-this', role=role, created_at=self.now)
        self.session = SimpleNamespace(id=uuid4(), user_id=self.user.id, created_at=self.now - timedelta(seconds=2),
                                       expires_at=self.now + timedelta(days=2), ended_at=None)
        data = {'sub': str(self.user.id)}
        if bound:
            data.update(sid=str(self.session.id), iat=int(self.now.timestamp()))
        self.token = create_access_token(data)
        self.queries = []

    async def rollback(self):
        pass

    async def scalar(self, query):
        if "to_regclass('public.workspace_account_security')" in str(query):
            return False
        assert 'gtfs_agencies.agency_name' in str(query)
        return 'Verified agency'

    async def execute(self, query):
        sql = str(query)
        self.queries.append(sql)
        if 'FROM users' in sql:
            result = self.user
        elif 'FROM public.auth_sessions' in sql:
            result = self.session
        elif 'FROM public.supervision_state' in sql:
            result = SimpleNamespace(schema_version=1, activated_at=None)
        elif sql.startswith('UPDATE public.auth_sessions'):
            return SimpleNamespace(rowcount=0)
        else:
            raise AssertionError(f'Business SQL ran before authorization: {sql}')
        return SimpleNamespace(scalar_one_or_none=lambda: result)


@pytest.mark.parametrize('role', ['admin', 'analyst', 'viewer', 'supervisor', 'unknown'])
@pytest.mark.parametrize('guard, allowed', [
    (require_admin, {'admin'}), (require_analyst, {'admin', 'analyst'}), (require_supervisor, {'supervisor'}),
])
def test_role_capabilities_are_explicit_and_supervisor_is_not_an_admin(role, guard, allowed):
    user = SimpleNamespace(role=role)
    if role in allowed:
        assert guard(user) is user
    else:
        with pytest.raises(HTTPException) as failure:
            guard(user)
        assert failure.value.status_code == 403


def test_unknown_role_requirement_fails_at_registration():
    with pytest.raises(ValueError):
        require_role('super-admin')


@pytest.mark.asyncio
@pytest.mark.parametrize('method, template', [r for r in authenticated_routes() if r not in SUPERVISOR_ROUTES])
@pytest.mark.parametrize('global_scope',[False,True])
async def test_supervisor_cannot_enter_any_unreviewed_handler(monkeypatch, method, template, global_scope):
    db = AuthOnlyDatabase(global_scope=global_scope)
    async def database():
        yield db
    monkeypatch.setitem(app.dependency_overrides, get_async_session, database)
    # No invalid body parsing: dependency rejection must precede business work.
    path = template
    import re
    path = re.sub(r'\{[^}]+\}', lambda m: 'prediction' if m.group() == '{kind}' else str(uuid4()), path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.request(method, path, json={} if method in {'POST', 'PUT', 'PATCH'} else None,
                                        headers={'Authorization': f'Bearer {db.token}'})
    assert response.status_code == 403, (method, template, response.text)
    assert response.json()['detail']['code'] == 'supervision_forbidden'
    assert len(db.queries) == 3


@pytest.mark.asyncio
async def test_unknown_future_authenticated_get_is_denied_before_handler():
    future = FastAPI()
    db = AuthOnlyDatabase()
    handler = AsyncMock(side_effect=AssertionError('Unreviewed handler ran'))
    @future.get('/future-private-preview')
    async def preview(user=Depends(get_current_user)):
        return await handler()
    async def database():
        yield db
    future.dependency_overrides[get_async_session] = database
    future.dependency_overrides[get_security_audit] = fake_audit
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=future), base_url='http://test') as client:
        response = await client.get('/future-private-preview', headers={'Authorization': f'Bearer {db.token}'})
    assert response.status_code == 403
    handler.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('global_scope',[False,True])
async def test_supervisor_me_response_never_serializes_password_hash(monkeypatch,global_scope):
    db = AuthOnlyDatabase(global_scope=global_scope)
    async def database():
        yield db
    monkeypatch.setitem(app.dependency_overrides, get_async_session, database)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/auth/me', headers={'Authorization': f'Bearer {db.token}'})
    assert response.status_code == 200
    assert response.json()['role'] == 'supervisor'
    assert 'never-return-this' not in response.text
    assert 'password_hash' not in response.text


@pytest.mark.asyncio
async def test_supervisor_legacy_token_is_never_upgraded_into_privileged_access(monkeypatch):
    db = AuthOnlyDatabase(bound=False)
    async def database():
        yield db
    monkeypatch.setitem(app.dependency_overrides, get_async_session, database)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/auth/me', headers={'Authorization': f'Bearer {db.token}'})
    assert response.status_code == 401
