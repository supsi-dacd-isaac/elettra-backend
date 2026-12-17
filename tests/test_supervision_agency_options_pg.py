"""Lightweight agency directory: actual PostgreSQL, session auth and grants."""

import pytest

from app.services.supervision import SupervisionReader
from test_supervision_api_pg import supervision, database, lifecycle, get  # noqa: F401
from test_auth_sessions_pg import login, headers


@pytest.mark.asyncio
async def test_agency_options_returns_all_names_and_ids_without_monitoring_aggregates(supervision, monkeypatch):
    x = supervision
    await x.c.execute("INSERT INTO public.gtfs_agencies(gtfs_agency_id,agency_name,agency_url,agency_timezone) "
                      "SELECT 'extra-' || n, 'Extra ' || n, 'https://example.invalid', 'Europe/Rome' "
                      "FROM generate_series(1,125) AS n")
    async def forbidden_reader(*args):
        raise AssertionError('Agency names must not initialize historical monitoring')
    monkeypatch.setattr(SupervisionReader, 'initialize', forbidden_reader)
    response = await get(x, '/agency-options')
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['schema_version'] == 1
    assert len(payload['items']) >= 128
    assert all(set(row) == {'id', 'name'} for row in payload['items'])
    assert {'id': str(x.data.agency), 'name': 'Agency A'} in payload['items']
    assert response.headers['cache-control'] == 'private, no-store'
    assert (await get(x, '/agency-options', q='ignored')).status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize('role', ['admin', 'analyst', 'viewer'])
async def test_agency_options_requires_supervisor_even_for_admin(supervision, role):
    x = supervision
    await x.c.execute('UPDATE public.users SET role=$1 WHERE id=$2', role, x.user)
    x.auth = headers(await login(x))
    assert (await get(x, '/agency-options')).status_code == 403


@pytest.mark.asyncio
async def test_agency_options_requires_a_valid_session(supervision):
    x = supervision
    assert (await x.client.get('/api/v1/supervision/agency-options')).status_code == 401
    await x.c.execute('UPDATE public.auth_sessions SET ended_at=clock_timestamp(),end_reason=\'logout\' WHERE user_id=$1', x.user)
    assert (await get(x, '/agency-options')).status_code == 401


@pytest.mark.asyncio
async def test_paginated_directory_preserves_statistics_only_when_requested(supervision, monkeypatch):
    from app.services import supervision as service
    x = supervision
    await x.c.execute("""INSERT INTO public.gtfs_agencies(gtfs_agency_id,agency_name,agency_url,agency_timezone)
        SELECT 'page-' || n, 'Page ' || n, 'https://example.invalid', 'Europe/Rome'
        FROM generate_series(1,22) AS n""")
    full = await get(x, '/agencies', q='Agency A')
    assert full.status_code == 200, full.text
    [agency] = full.json()['items']
    assert agency['current_work_counts']['optimization'] > 0

    def forbid_aggregates(*args):
        pytest.fail('Directory and empty pages must skip work attribution')
    monkeypatch.setattr(service, 'work_context', forbid_aggregates)
    compact = await get(x, '/agencies', q='Agency A', include_work_counts='false')
    assert compact.json()['items'] == [{k: v for k, v in agency.items() if k != 'current_work_counts'}]
    seen = []
    for offset in (0, 20):
        response = await get(x, '/agencies', q='Page ', include_work_counts='false', skip=offset)
        assert response.status_code == 200
        assert response.json()['total'] == 22
        seen.extend(item['id'] for item in response.json()['items'])
    assert len(set(seen)) == len(seen) == 22
    for filters in ({}, {'include_work_counts': 'false'}):
        response = await get(x, '/agencies', q='absent-agency', **filters)
        assert response.json()['items'] == [] and response.json()['total'] == 0
