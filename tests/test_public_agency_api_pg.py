"""Actual public HTTP contracts on the guarded, disposable PostgreSQL DB."""


import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.core.public_agency_config import PublicAgencySettings
from app.database import get_async_session
from app.routers.agency import router, public_agency_reads
from app.services.public_agencies import PublicAgencyReads, MAX_FIELD_CHARACTERS
from test_supervision_schema_pg import database, RUNTIME  # noqa: F401


@pytest_asyncio.fixture
async def public_api(database):
    c = database.connection
    await c.execute(f'GRANT SELECT ON public.gtfs_agencies TO {RUNTIME}')
    # More than one legacy page, including duplicate names for stable ordering.
    await c.execute("INSERT INTO public.gtfs_agencies(gtfs_agency_id,agency_name,agency_url,agency_timezone,agency_email) "
                    "SELECT 'code-' || lpad(n::text,3,'0'), 'Agency ' || lpad(n::text,3,'0'), "
                    "'https://PRIVATE-CANARY.invalid', 'Europe/Rome', 'PRIVATE-CANARY@example.invalid' "
                    "FROM generate_series(1,125) AS n")
    app = FastAPI()
    app.include_router(router, prefix='/api/v1/agency')
    reads = PublicAgencyReads(PublicAgencySettings())
    async def sessions():
        async with database.sessions() as db:
            yield db
    app.dependency_overrides[get_async_session] = sessions
    app.dependency_overrides[public_agency_reads] = lambda: reads
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=('198.51.100.10', 123)), base_url='http://test') as client:
        yield client, reads, database, app


@pytest.mark.asyncio
async def test_public_directory_is_complete_minimal_ordered_and_identity_independent(public_api):
    client, reads, db, app = public_api
    before = await db.connection.fetchval('SELECT count(*) FROM public.gtfs_agencies')
    response = await client.get('/api/v1/agency/agency-options')
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'public, max-age=3600'
    payload = response.json()
    assert payload['schema_version'] == 1 and len(payload['items']) == 125
    assert all(set(row) == {'id', 'agency_name', 'gtfs_agency_id'} for row in payload['items'])
    assert [row['agency_name'] for row in payload['items']] == sorted(row['agency_name'] for row in payload['items'])
    assert 'PRIVATE-CANARY' not in response.text
    client.cookies.set('session', 'invalid')
    assert (await client.get('/api/v1/agency/agency-options', headers={'Authorization': 'Bearer invalid'})).content == response.content
    # A cached directory continues working when the runtime DB loses SELECT.
    await db.connection.execute(f'REVOKE SELECT ON public.gtfs_agencies FROM {RUNTIME}')
    assert (await client.get('/api/v1/agency/agency-options')).content == response.content
    assert await db.connection.fetchval('SELECT count(*) FROM public.gtfs_agencies') == before


@pytest.mark.asyncio
async def test_existing_public_list_keeps_fields_pages_and_search(public_api):
    client, reads, db, app = public_api
    base = '/api/v1/agency/agencies/'
    first = await client.get(base, params={'limit':100})
    second = await client.get(base, params={'skip':100, 'limit':100})
    assert first.status_code == second.status_code == 200
    assert len(first.json()) == 100 and len(second.json()) == 25
    assert set(first.json()[0]) == {'id','agency_name','gtfs_agency_id','agency_url','agency_timezone','agency_lang','agency_phone','agency_fare_url','agency_email'}
    assert {row['id'] for row in first.json()}.isdisjoint(row['id'] for row in second.json())
    assert first.headers['cache-control'] == 'no-store'
    for search in ['CODE-125', 'agency 125']:
        response = await client.get(base, params={'search':search})
        assert [row['gtfs_agency_id'] for row in response.json()] == ['code-125']
    # Legacy wildcard semantics and ignored extra parameters stay compatible.
    assert len((await client.get(base, params={'search':'%','limit':100,'unused':'x'})).json()) == 100
    assert (await client.get(base, params={'search':"'; DROP TABLE gtfs_agencies; --"})).json() == []
    assert await db.connection.fetchval('SELECT count(*) FROM public.gtfs_agencies') == 125


@pytest.mark.asyncio
@pytest.mark.parametrize('path,params', [('/agency-options',{'q':'x'}), ('/agency-options',{'q':['a','b']}),
    ('/agencies/',{'skip':-1}), ('/agencies/',{'skip':2**63}), ('/agencies/',{'limit':101}),
    ('/agencies/',{'search':'x'*101}), ('/agencies/',{'search':'\0'})])
async def test_bad_inputs_are_rejected_without_caching(public_api, path, params):
    client, reads, db, app = public_api
    response = await client.get('/api/v1/agency'+path, params=params)
    assert response.status_code == 422, response.text
    assert 'public' not in response.headers.get('cache-control','')
    assert reads._cached is None


@pytest.mark.asyncio
async def test_both_public_lists_share_a_real_limit_but_other_ips_have_their_own_budget(public_api):
    client, reads, db, app = public_api
    reads.limiter.maximum = 2
    assert (await client.get('/api/v1/agency/agency-options')).status_code == 200
    assert (await client.get('/api/v1/agency/agencies/')).status_code == 200
    response = await client.get('/api/v1/agency/agency-options', headers={'X-Real-IP':'8.8.8.8','X-Forwarded-For':'1.1.1.1'})
    assert response.status_code == 429
    assert int(response.headers['retry-after']) > 0
    assert response.headers['cache-control'] == 'no-store'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=('198.51.100.11',123)), base_url='http://test') as other:
        assert (await other.get('/api/v1/agency/agency-options')).status_code == 200


@pytest.mark.asyncio
async def test_database_errors_do_not_leak_or_cache_and_retry_can_succeed(public_api):
    client, reads, db, app = public_api
    await db.connection.execute(f'REVOKE SELECT ON public.gtfs_agencies FROM {RUNTIME}')
    for path in ['/agency-options','/agencies/']:
        response = await client.get('/api/v1/agency'+path)
        assert response.status_code == 503
        assert response.headers['cache-control'] == 'no-store'
        assert 'gtfs_agencies' not in response.text and 'permission' not in response.text
    assert reads._cached is None
    await db.connection.execute(f'GRANT SELECT ON public.gtfs_agencies TO {RUNTIME}')
    assert (await client.get('/api/v1/agency/agency-options')).status_code == 200


@pytest.mark.asyncio
async def test_oversized_legacy_columns_fail_without_changing_or_truncating_data(public_api):
    client, reads, db, app = public_api
    name = 'x' * (MAX_FIELD_CHARACTERS + 20)
    await db.connection.execute("UPDATE public.gtfs_agencies SET agency_name=$1 WHERE gtfs_agency_id='code-001'", name)
    for path in ['/agency-options','/agencies/?search=code-001']:
        response = await client.get('/api/v1/agency'+path)
        assert response.status_code == 503
    assert await db.connection.fetchval("SELECT agency_name FROM public.gtfs_agencies WHERE gtfs_agency_id='code-001'") == name
    assert reads._cached is None


@pytest.mark.asyncio
async def test_other_agency_methods_and_authenticated_details_do_not_become_public(public_api):
    client, reads, db, app = public_api
    assert (await client.post('/api/v1/agency/agency-options')).status_code == 405
    aid = await db.connection.fetchval('SELECT id FROM public.gtfs_agencies LIMIT 1')
    assert (await client.get(f'/api/v1/agency/agencies/{aid}')).status_code == 401
    assert (await client.post('/api/v1/agency/agencies/',json={})).status_code == 401


@pytest.mark.asyncio
async def test_row_and_byte_limits_never_become_a_successful_partial_directory(public_api):
    client, reads, db, app = public_api
    reads.policy.max_directory_rows = 100
    assert (await client.get('/api/v1/agency/agency-options')).status_code == 503
    assert reads._cached is None
    reads.policy.max_directory_rows = 5000
    reads.policy.max_response_bytes = 1024
    for path in ['/agency-options', '/agencies/']:
        response = await client.get('/api/v1/agency'+path)
        assert response.status_code == 503
        assert response.headers['cache-control'] == 'no-store'
    assert reads._cached is None
    reads.policy.max_response_bytes = 2 * 1024 * 1024
    assert len((await client.get('/api/v1/agency/agency-options')).json()['items']) == 125
