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
async def test_agency_directory_never_computes_work_statistics(supervision, monkeypatch):
    x = supervision
    await x.c.execute("""INSERT INTO public.gtfs_agencies(gtfs_agency_id,agency_name,agency_url,agency_timezone)
        SELECT 'page-' || n, 'Page ' || n, 'https://example.invalid', 'Europe/Rome'
        FROM generate_series(1,22) AS n""")
    async def forbid_aggregates(*args):
        pytest.fail('Listing agencies must never compute work statistics')
    monkeypatch.setattr(SupervisionReader, 'agency_work_count', forbid_aggregates)
    response = await get(x, '/agencies', q='Agency A')
    assert response.status_code == 200, response.text
    [agency] = response.json()['items']
    assert set(agency) == {'id', 'name', 'timezone', 'current_user_count'}
    for value in ('true', 'false'):
        assert (await get(x, '/agencies', include_work_counts=value)).status_code == 422
    overview = await get(x, '/overview')
    assert overview.status_code == 200 and overview.json()['current_work_counts'] is None
    seen = []
    for offset in (0, 20):
        response = await get(x, '/agencies', q='Page ', skip=offset)
        assert response.status_code == 200
        assert response.json()['total'] == 22
        seen.extend(item['id'] for item in response.json()['items'])
    assert len(set(seen)) == len(seen) == 22
    empty = await get(x, '/agencies', q='absent-agency')
    assert empty.json()['items'] == [] and empty.json()['total'] == 0


@pytest.mark.asyncio
async def test_single_agency_overview_counts_match_saved_lists_outside_activity_window(supervision):
    from app.services.supervision_context import WORK_MODELS
    x = supervision
    agency = x.data.agency
    window = {'from': '2020-01-01T00:00:00Z', 'to': '2020-01-02T00:00:00Z'}
    overview = await get(x, '/overview', agency_id=agency, **window)
    assert overview.status_code == 200, overview.text
    counts = overview.json()['current_work_counts']
    assert overview.json()['prediction_runs']['total'] == 0
    assert counts['prediction'] > 0
    assert set(counts) == set(WORK_MODELS)
    for kind in WORK_MODELS:
        if kind in ('prediction', 'optimization'):
            response = await get(x, '/runs', kind=kind, agency_id=agency)
        else:
            path = '/analyses' if kind == 'analysis' else '/resources/' + kind
            response = await get(x, path, agency_id=agency)
        assert response.status_code == 200, response.text
        assert counts[kind] == response.json()['total']
