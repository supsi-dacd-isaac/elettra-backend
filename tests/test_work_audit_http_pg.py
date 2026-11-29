"""Authenticated HTTP writes use the audited production session class."""

import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.database import get_async_session
from app.services.work_audit import WorkAuditAsyncSession, WorkAuditSession
from main import app
from test_auth_sessions_pg import lifecycle, login, headers  # noqa: F401
from test_supervision_schema_pg import database, RUNTIME  # noqa: F401


@pytest_asyncio.fixture
async def http_work(lifecycle, monkeypatch):
    x = lifecycle
    tables = await x.c.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename NOT IN ('audit_events','auth_sessions','supervision_state','supervision_agency_provenance')")
    for row in tables:
        await x.c.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON public.{row[0]} TO {RUNTIME}')
    sessions = async_sessionmaker(x.db.sessions.kw['bind'], class_=WorkAuditAsyncSession,
                                 sync_session_class=WorkAuditSession, expire_on_commit=False)
    async def application_db():
        async with sessions() as db:
            yield db
    monkeypatch.setitem(app.dependency_overrides, get_async_session, application_db)
    monkeypatch.setattr('app.services.security_audit.get_security_audit', lambda: x.audit)
    x.headers = headers(await login(x))
    yield x


@pytest.mark.asyncio
async def test_http_model_crud_validation_and_owner_checks_publish_only_committed_changes(http_work):
    x = http_work
    payload = dict(name='Audit test', user_id=str(x.user), specs={
        'bus_length_m': 12, 'empty_weight_kg': 12000, 'battery_pack_size_kwh': 40,
        'battery_pack_weight_kg': 274, 'min_battery_packs': 6, 'max_battery_packs': 10,
        'max_passengers': 80,
    })
    base = '/api/v1/user/bus-models/'
    invalid = await x.client.post(base, json={**payload, 'specs': {}}, headers=x.headers)
    assert invalid.status_code == 422
    forbidden = await x.client.post(base, json={**payload, 'user_id': str(uuid4())}, headers=x.headers)
    assert forbidden.status_code == 403
    response = await x.client.post(base, json=payload, headers=x.headers)
    assert response.status_code == 200, response.text
    rid = response.json()['id']
    updated = await x.client.put(base + rid, json={'description': 'Do not copy this into the log'}, headers=x.headers)
    assert updated.status_code == 200, updated.text
    removed = await x.client.delete(base + rid, headers=x.headers)
    assert removed.status_code == 200, removed.text
    rows = await x.c.fetch("SELECT * FROM public.audit_events WHERE action LIKE 'work.%' ORDER BY recorded_at,id")
    assert [row['action'] for row in rows] == ['work.created', 'work.updated', 'work.deleted']
    assert all(row['actor_user_id'] == x.user and row['owner_user_id'] == x.user for row in rows)
    assert all(row['resource_agency_id'] == x.agency and row['session_id'] for row in rows)
    assert json.loads(rows[1]['metadata']) == {'changed_fields': ['description']}
    assert len({row['request_id'] for row in rows}) == 3


@pytest.mark.asyncio
async def test_http_audit_failure_returns_503_and_leaves_no_business_row(http_work):
    x = http_work
    await x.c.execute('REVOKE INSERT ON public.audit_events FROM elettra_audit_writer')
    try:
        response = await x.client.post('/api/v1/user/depots/', headers=x.headers,
            json={'name': 'Must roll back', 'user_id': str(x.user), 'latitude': 46.0, 'longitude': 8.0})
        assert response.status_code == 503, response.text
        assert not await x.c.fetchval("SELECT EXISTS(SELECT FROM public.depots WHERE name='Must roll back')")
        assert not await x.c.fetchval("SELECT EXISTS(SELECT FROM public.gtfs_stops WHERE stop_name='Must roll back')")
        assert x.audit.failed
    finally:
        await x.c.execute('GRANT INSERT ON public.audit_events TO elettra_audit_writer')
