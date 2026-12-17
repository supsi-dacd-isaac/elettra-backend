"""Supervisor reads against real PostgreSQL, session auth and restricted grants."""

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.routers.supervision import get_supervision_sessions
from main import app
from test_auth_sessions_pg import lifecycle, login, headers  # noqa: F401
from test_supervision_schema_pg import database, seed_owner, RUNTIME  # noqa: F401


BASE = '/api/v1/supervision'
CANARY = 'never-expose-this-private-canary'


@pytest_asyncio.fixture
async def supervision(lifecycle, monkeypatch):
    x = lifecycle
    c = x.c
    # Baseline monitoring regressions deliberately retain an expansion-era
    # affiliated actor. Global list/count/provenance behavior is follow-up step 5;
    # global authentication and real operator transitions have dedicated suites.
    await c.execute("UPDATE public.users SET role='supervisor' WHERE id=$1", x.user)
    x.auth = headers(await login(x))
    tables = await c.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename NOT IN ('audit_events','auth_sessions','supervision_state','supervision_agency_provenance')")
    for row in tables:
        await c.execute(f'GRANT SELECT ON public.{row[0]} TO {RUNTIME}')
    monkeypatch.setitem(app.dependency_overrides, get_supervision_sessions, lambda: x.db.sessions)
    a, owner = await seed_owner(c)
    b, other = await seed_owner(c)
    await c.execute("UPDATE public.gtfs_agencies SET agency_name='Agency A' WHERE id=$1", a)
    await c.execute("UPDATE public.gtfs_agencies SET agency_name='Agency B' WHERE id=$1", b)
    await c.execute("UPDATE public.users SET full_name='Name_100%',created_at=clock_timestamp()-interval '10 days' WHERE id=$1", owner)
    model, bus, shift, route, trip, aux, stop, depot, pred, legacy, opt, analysis, event = [uuid4() for _ in range(13)]
    await c.execute("INSERT INTO public.buses_models(id,user_id,name,specs) VALUES($1,$2,'Saved model',$3)", model, owner,
                    json.dumps({'bus_length_m': 12, 'password_hash': CANARY, 'nested': {'apiKey': CANARY, 'capacity': 100}}))
    await c.execute("INSERT INTO public.buses(id,user_id,bus_model_id,name) VALUES($1,$2,$3,'Bus')", bus, owner, model)
    await c.execute("INSERT INTO public.shifts(id,bus_id,name,programme) VALUES($1,$2,'Block','{\"version\":1}')", shift, bus)
    calendar = await c.fetchval("INSERT INTO public.gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date) "
                               "VALUES('test',1,1,1,1,1,1,1,'2026-01-01','2026-12-31') RETURNING id")
    await c.execute("INSERT INTO public.gtfs_routes(id,route_id,agency_id,route_short_name) VALUES($1,$2,$3,'Route')", route, str(route), a)
    for rid, status in [(trip, 'gtfs'), (aux, 'transfer')]:
        await c.execute("INSERT INTO public.gtfs_trips(id,route_id,service_id,gtfs_service_id,trip_id,status) VALUES($1,$2,$3,'test',$4,$5)", rid, route, calendar, str(rid), status)
    await c.execute("INSERT INTO public.elevation_profile_jobs(trip_id,payload,output_object_name) VALUES($1,$2,$3)", aux,
                    json.dumps({'owner_user_id': str(owner), 'token': CANARY}), 'private/' + CANARY)
    await c.execute("INSERT INTO public.gtfs_stops(id,stop_id,stop_name,stop_lat,stop_lon) VALUES($1,$2,'Saved stop',46,8)", stop, str(stop))
    await c.execute("INSERT INTO public.depots(id,user_id,name,stop_id) VALUES($1,$2,'Depot',$3)", depot, owner, stop)
    await c.execute("INSERT INTO public.shifts_structures(shift_id,trip_id,sequence_number) VALUES($1,$2,1)", shift, trip)
    await c.execute("INSERT INTO public.gtfs_stops_times(trip_id,stop_id,stop_sequence,departure_time) VALUES($1,$2,1,'08:00:00')", trip, stop)
    await c.execute("INSERT INTO public.prediction_runs(id,user_id,shift_id,bus_model_id,model_name,external_temp_celsius,status,agency_id_at_creation,agency_name_at_creation,"
                    "created_at,started_at,completed_at,summary) VALUES($1,$2,$3,$4,'saved-model',20,'completed',$5,'Agency A',clock_timestamp()-interval '30 minutes',"
                    "clock_timestamp()-interval '25 minutes',clock_timestamp()-interval '20 minutes',$6)", pred, owner, shift, model, a,
                    json.dumps({'energy_kwh': 100, 'error': CANARY, 'nested': {'Authorization': CANARY}, 'download': 'https://minio.invalid/private?token=' + CANARY}))
    await c.execute("INSERT INTO public.prediction_runs(id,user_id,shift_id,bus_model_id,model_name,external_temp_celsius,status) VALUES($1,$2,$3,$4,'saved-model',20,'pending')", legacy, owner, shift, model)
    await c.execute("INSERT INTO public.optimization_runs(id,user_id,mode,input_params,status) VALUES($1,$2,'battery_only',$3,'completed')", opt, owner,
                    json.dumps({'shift_ids': [str(shift)], 'prediction_run_ids': [str(pred)], 'min_soc': .2, 'secret': CANARY}))
    await c.execute("INSERT INTO public.yearly_analysis(id,name,optimization_run_id,features) VALUES($1,'Annual',$2,$3)", analysis, opt,
                    json.dumps({'_owner_user_id': str(owner), 'assumptions': {'life_years': 10}, 'results': {'energy': 100}, 'password': CANARY}))
    await c.execute("UPDATE public.prediction_runs SET yearly_analysis_id=$1 WHERE id=$2", analysis, pred)
    deleted_id = uuid4()
    await c.execute("INSERT INTO public.audit_events(id,category,action,outcome,actor_kind,owner_user_id,resource_agency_id,resource_agency_name,resource_type,resource_id,metadata,"
                    "subject_hash,hash_key_version,deduplication_key) VALUES($1,'activity','work.deleted','succeeded','system',$2,$3,'Agency A','bus_model',$4,$5,$6,'test','test-event')",
                    event, owner, a, deleted_id, json.dumps({'password_hash': CANARY, 'download_url': CANARY}), 'a' * 64)
    x.data = SimpleNamespace(agency=a, owner=owner, other_agency=b, other=other, model=model, bus=bus, shift=shift, route=route,
                             trip=trip, aux=aux, stop=stop, depot=depot, pred=pred, legacy=legacy, opt=opt, analysis=analysis, event=event)
    yield x


async def get(x, path, **params):
    return await x.client.get(BASE + path, params=params, headers=x.auth)


@pytest.mark.asyncio
async def test_every_supervision_surface_reads_saved_data_and_redacts_private_material(supervision):
    x, d = supervision, supervision.data
    paths = ['/overview', '/agencies', '/users', f'/users/{d.owner}', '/sessions', '/events', f'/events/{d.event}',
             '/runs', f'/runs/prediction/{d.pred}', f'/runs/optimization/{d.opt}', '/analyses', f'/analyses/{d.analysis}']
    for kind, rid in [('bus-models', d.model), ('buses', d.bus), ('depots', d.depot), ('shifts', d.shift), ('auxiliary-trips', d.aux), ('gtfs-routes', d.route)]:
        paths += [f'/resources/{kind}', f'/resources/{kind}/{rid}']
    for path in paths:
        response = await get(x, path)
        assert response.status_code == 200, (path, response.text)
        assert response.headers['cache-control'] == 'private, no-store'
        assert CANARY not in response.text and '"subject_hash"' not in response.text
        assert '"password_hash"' not in response.text and 'https://minio' not in response.text
        assert response.json()['meta']['schema_version'] == 1
        if '/resources/' not in path and path.rsplit('/', 1)[-1] in {str(d.owner), str(d.event), str(d.pred), str(d.opt), str(d.analysis)}:
            assert response.json()['read_only'] is True


@pytest.mark.asyncio
async def test_attribution_filters_intersect_and_saved_durations_are_not_invented(supervision):
    x, d = supervision, supervision.data
    recorded = await get(x, '/runs', agency_id=d.agency, user_id=d.owner, kind='prediction', status='completed', agency_context_source='recorded')
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()['total'] == 1
    item = recorded.json()['items'][0]
    assert item['id'] == str(d.pred) and 299 <= item['duration_seconds'] <= 301
    derived = await get(x, '/runs', agency_context_source='derived_current', kind='prediction')
    assert [r['id'] for r in derived.json()['items']] == [str(d.legacy)]
    assert derived.json()['items'][0]['duration_seconds'] is None
    empty = await get(x, '/runs', agency_id=d.other_agency, user_id=d.owner)
    assert empty.json()['items'] == [] and empty.json()['total'] == 0


@pytest.mark.asyncio
async def test_unknown_and_conflicting_legacy_context_is_visible_without_repair(supervision):
    x, d = supervision, supervision.data
    await x.c.execute('UPDATE public.users SET company_id=$1 WHERE id=$2', d.other_agency, d.owner)
    response = await get(x, '/runs', kind='prediction', agency_context_source='unknown')
    assert response.status_code == 200, response.text
    assert [r['id'] for r in response.json()['items']] == [str(d.legacy)]
    assert 'conflicting_agency_evidence' in response.json()['items'][0]['integrity_warnings']
    recorded = await get(x, f'/runs/prediction/{d.pred}')
    assert recorded.json()['agency_id'] == str(d.agency)
    assert recorded.json()['agency_context_source'] == 'recorded'
    assert await x.c.fetchval('SELECT agency_id_at_creation FROM public.prediction_runs WHERE id=$1', d.legacy) is None


@pytest.mark.asyncio
async def test_detail_reads_audit_exactly_once_lists_do_not_recurse_and_deleted_targets_remain(supervision):
    x, d = supervision, supervision.data
    before = await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='supervision.detail_viewed'")
    await get(x, '/events')
    await get(x, '/runs')
    assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='supervision.detail_viewed'") == before
    response = await get(x, f'/events/{d.event}')
    assert response.status_code == 200
    assert response.json()['resource_id']
    assert response.json()['metadata'] == {}
    viewed = await x.c.fetch("SELECT * FROM public.audit_events WHERE action='supervision.detail_viewed'")
    assert len(viewed) == before + 1
    assert viewed[0]['resource_id'] == d.event
    assert viewed[0]['actor_user_id'] == x.user and viewed[0]['owner_user_id'] == d.owner


@pytest.mark.asyncio
async def test_detail_audit_failure_withholds_private_response(supervision):
    x, d = supervision, supervision.data
    await x.c.execute('REVOKE INSERT ON public.audit_events FROM elettra_audit_writer')
    try:
        response = await get(x, f'/runs/prediction/{d.pred}')
        assert response.status_code == 503, response.text
        assert response.json()['detail']['code'] == 'supervision_unavailable'
        assert 'saved-model' not in response.text
        assert x.audit.failed
        assert response.headers['cache-control'] == 'private, no-store'
    finally:
        await x.c.execute('GRANT INSERT ON public.audit_events TO elettra_audit_writer')


@pytest.mark.asyncio
@pytest.mark.parametrize('path,params', [
    ('/events', {'from': '2026-01-01'}), ('/events', {'from': '2026-01-02T00:00:00Z', 'to': '2026-01-01T00:00:00Z'}),
    ('/overview', {'from': '2020-01-01T00:00:00Z'}), ('/runs', {'status': 'invented'}), ('/sessions', {'status': 'online'}),
    ('/events', {'action': 'unknown.action'}), ('/events', {'resource_type': 'users_secret'}), ('/users', {'limit': 10}),
    ('/users', {'skip': -1}), ('/users', {'q': 'x' * 101}), ('/runs', {'agency_id': 'invalid'}), ('/analyses', {'kind': 'optimization'}),
    ('/resources/depots', {'from': '2026-01-01T00:00:00Z'}), ('/agencies', {'from': '2026-01-01T00:00:00Z'}),
    ('/runs', {'actor_user_id': str(uuid4())}), ('/resources/users', {}), ('/runs/unknown/' + str(uuid4()), {}),
])
async def test_unknown_inapplicable_and_invalid_filters_never_broaden_queries(supervision, path, params):
    response = await get(supervision, path, **params)
    assert response.status_code == 422, response.text
    assert response.headers['cache-control'] == 'private, no-store'


@pytest.mark.asyncio
async def test_name_search_escapes_wildcards_and_pages_are_deterministic(supervision):
    x = supervision
    response = await get(x, '/users', q='_100%')
    assert response.status_code == 200, response.text
    assert response.json()['total'] == 1
    for _ in range(25):
        await seed_owner(x.c)
    first = await get(x, '/users', limit=20)
    second = await get(x, '/users', limit=20, skip=20)
    assert first.json()['total'] == second.json()['total'] == 28
    assert first.json()['has_next'] and second.json()['has_previous']
    assert not {i['id'] for i in first.json()['items']} & {i['id'] for i in second.json()['items']}


@pytest.mark.asyncio
async def test_postgres_snapshot_is_read_only_even_if_a_future_handler_attempts_a_write(supervision):
    from sqlalchemy.exc import DBAPIError
    async with supervision.db.sessions() as db:
        await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        with pytest.raises(DBAPIError, match='read-only transaction'):
            await db.execute(text('UPDATE public.users SET full_name=full_name'))


READ_PATHS = ['/overview', '/agencies', '/users', '/users/{owner}', '/sessions', '/events', '/events/{event}',
              '/runs', '/runs/prediction/{pred}', '/analyses', '/analyses/{analysis}', '/resources/depots', '/resources/depots/{depot}']


@pytest.mark.asyncio
@pytest.mark.parametrize('role', ['admin', 'analyst', 'viewer'])
async def test_every_new_read_is_supervisor_only_and_does_not_inherit_admin_privilege(supervision, role):
    x, d = supervision, supervision.data
    await x.c.execute('UPDATE public.users SET role=$1 WHERE id=$2', role, x.user)
    for path in READ_PATHS:
        response = await get(x, path.format(**vars(d)))
        assert response.status_code == 403, (role, path, response.text)
        assert response.json()['detail']['code'] == 'supervision_forbidden'
        assert response.headers['cache-control'] == 'private, no-store'
    assert not await x.c.fetchval("SELECT EXISTS(SELECT FROM public.audit_events WHERE action='supervision.detail_viewed')")


@pytest.mark.asyncio
@pytest.mark.parametrize('credential', ['missing', 'legacy', 'revoked'])
async def test_missing_legacy_and_revoked_tokens_cannot_inspect_private_data(supervision, credential):
    from app.core.auth import create_access_token
    x = supervision
    auth = x.auth
    if credential == 'missing':
        auth = {}
    elif credential == 'legacy':
        auth = {'Authorization': 'Bearer ' + create_access_token({'sub': str(x.user)})}
    else:
        await x.c.execute("UPDATE public.auth_sessions SET ended_at=clock_timestamp(),end_reason='operator_revoked' WHERE user_id=$1", x.user)
    response = await x.client.get(BASE + '/runs', headers=auth)
    assert response.status_code == 401, response.text
    assert response.headers['cache-control'] == 'private, no-store'


@pytest.mark.asyncio
async def test_overview_distinguishes_active_people_logins_submissions_and_physical_runs(supervision):
    x, d = supervision, supervision.data
    for _ in range(2):
        await x.c.execute("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,expires_at) VALUES($1,$2,'Agency A',clock_timestamp()+interval '1 day')", d.owner, d.agency)
    for action, agency in [('auth.login_succeeded', d.agency), ('auth.login_succeeded', d.other_agency), ('simulation.submitted', d.agency)]:
        await x.c.execute("INSERT INTO public.audit_events(category,action,outcome,actor_kind,owner_user_id,resource_agency_id,resource_agency_name,deduplication_key) "
                          "VALUES('activity',$1,'succeeded','system',$2,$3,'Recorded agency',$4)", action, d.owner, agency, str(uuid4()))
    # A historical selection must not redefine the current presence window.
    now = datetime.now(timezone.utc)
    response = await get(x, '/overview', agency_id=d.agency, **{'from': (now-timedelta(days=1)).isoformat(), 'to': (now+timedelta(minutes=1)).isoformat()})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['attribution_bases']['saved_work'] == 'recorded_then_preserved_then_workspace_then_consistently_derived_agency'
    assert body['active_users_last_15_minutes'] == 1
    assert body['login_successes'] == 1 and body['simulation_submissions'] == 1
    assert body['prediction_runs'] == {'total': 2, 'pending': 1, 'running': 0, 'completed': 1, 'failed': 0, 'other': 0}
    assert body['optimization_runs']['total'] == 1
    historical = await get(x, '/overview', agency_id=d.agency, **{'from': (now-timedelta(days=2)).isoformat(), 'to': (now-timedelta(days=1)).isoformat()})
    assert historical.json()['active_users_last_15_minutes'] == 1
    assert historical.json()['login_successes'] == 0 and historical.json()['prediction_runs']['total'] == 0


@pytest.mark.asyncio
async def test_overview_counts_mixed_attribution_at_period_boundaries(supervision, monkeypatch):
    from app.services import supervision_runs
    x, d = supervision, supervision.data
    # Force multiple legacy batches and keep a directly recorded run in the same group.
    monkeypatch.setattr(supervision_runs, 'CONTEXT_BATCH_SIZE', 1)
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    for instant, agency in [(start, d.agency), (start, None), (start, None),
                            (end, None), (start - timedelta(seconds=1), d.agency)]:
        await x.c.execute("""INSERT INTO public.prediction_runs
            (id, user_id, shift_id, bus_model_id, model_name, external_temp_celsius,
             status, agency_id_at_creation, agency_name_at_creation, created_at)
            VALUES ($1,$2,$3,$4,'historical',20,'completed',$5,$6,$7)""",
                          uuid4(), d.owner, d.shift, d.model, agency, 'Agency A' if agency else None, instant)
    period = {'from': start.isoformat(), 'to': end.isoformat()}
    for filters, expected in [({}, 3), ({'agency_id': d.agency}, 3), ({'agency_id': d.other_agency}, 0)]:
        response = await get(x, '/overview', **filters, **period)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['prediction_runs']['total'] == result['prediction_runs']['completed'] == expected
        assert sum(row['prediction_runs'] for row in result['agency_distribution']) == expected


@pytest.mark.asyncio
async def test_retention_hides_old_rows_but_preserves_old_valid_sessions_and_coverage(supervision):
    x, d = supervision, supervision.data
    expired_event = uuid4()
    await x.c.execute("INSERT INTO public.audit_events(id,occurred_at,category,action,outcome,actor_kind,deduplication_key) "
                      "VALUES($1,clock_timestamp()-interval '181 days','activity','work.created','succeeded','system',$2)", expired_event, str(expired_event))
    security = uuid4()
    await x.c.execute("INSERT INTO public.audit_events(id,occurred_at,category,action,outcome,actor_kind,deduplication_key) "
                      "VALUES($1,clock_timestamp()-interval '31 days','security','auth.login_failed','failed','anonymous',$2)", security, str(security))
    for valid in (False, True):
        await x.c.execute("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,created_at,last_seen_at,expires_at) "
                          "VALUES($1,$2,'Agency A',clock_timestamp()-interval '100 days',clock_timestamp()-interval '50 days',"
                          + ("clock_timestamp()+interval '1 day')" if valid else "clock_timestamp()-interval '40 days')"), d.owner, d.agency)
    events = await get(x, '/events', **{'from': (datetime.now(timezone.utc)-timedelta(days=365)).isoformat()})
    assert events.status_code == 200, events.text
    assert str(expired_event) not in [r['id'] for r in events.json()['items']]
    assert str(security) not in [r['id'] for r in events.json()['items']]
    assert (await get(x, f'/events/{expired_event}')).status_code == 404
    sessions = await get(x, '/sessions', user_id=d.owner)
    assert sessions.json()['total'] == 1 and sessions.json()['items'][0]['status'] == 'valid'
    meta = events.json()['meta']
    assert meta['security_counts_are_sampled'] is True and meta['coverage_complete_for_requested_window'] is False
    assert meta['audit_enabled_at']
    work = (await get(x, '/runs')).json()
    assert work['meta']['coverage']['saved_work']['current_records_only'] is True
    assert work['meta']['coverage_complete_for_requested_window'] is True


@pytest.mark.asyncio
async def test_missing_saved_results_and_deleted_related_records_do_not_trigger_calculations(supervision, monkeypatch):
    from unittest.mock import AsyncMock
    x, d = supervision, supervision.data
    for target in ['app.services.prediction.predict_shift_consumption', 'app.services.optimization.run_optimization',
                   'app.services.yearly_weather_recalculation.resolve_analysis_weather_binding']:
        monkeypatch.setattr(target, AsyncMock(side_effect=AssertionError('Read attempted a calculation')))
    before = await x.c.fetch("SELECT id,status,summary,started_at,completed_at FROM public.prediction_runs ORDER BY id")
    pending = await get(x, f'/runs/prediction/{d.legacy}')
    assert pending.json()['availability'] == 'not_computed'
    assert pending.json()['results'] is None and pending.json()['started_at'] is None
    no_result = await get(x, f'/runs/optimization/{d.opt}')
    assert no_result.json()['availability'] == 'unavailable' and no_result.json()['results'] is None
    annual = await get(x, f'/analyses/{d.analysis}')
    assert annual.json()['results'] == {'results': {'energy': 100}}
    assert await x.c.fetch("SELECT id,status,summary,started_at,completed_at FROM public.prediction_runs ORDER BY id") == before
    await x.c.execute('DELETE FROM public.prediction_runs WHERE id=$1', d.pred)
    deleted = await get(x, f'/runs/optimization/{d.opt}')
    ref = next(r for r in deleted.json()['references'] if r['id'] == str(d.pred))
    assert ref['available'] is False and ref['detail_url'] is None
    assert (await get(x, f'/runs/prediction/{d.pred}')).status_code == 404


@pytest.mark.asyncio
async def test_invalid_legacy_owner_marker_is_inspectable_and_not_cast_or_repaired(supervision):
    x, d = supervision, supervision.data
    await x.c.execute("UPDATE public.yearly_analysis SET features=jsonb_set(features,'{_owner_user_id}','\"invalid-owner\"') WHERE id=$1", d.analysis)
    response = await get(x, f'/analyses/{d.analysis}')
    assert response.status_code == 200, response.text
    assert response.json()['owner_user_id'] is None
    assert response.json()['agency_context_source'] == 'unknown'
    assert 'invalid_owner_marker' in response.json()['integrity_warnings']


@pytest.mark.asyncio
async def test_counts_and_items_share_a_repeatable_snapshot_during_concurrent_inserts(supervision, monkeypatch):
    from contextlib import asynccontextmanager
    x = supervision
    inserted = False
    class SnapshotProxy:
        def __init__(self, db): self.db = db
        def __getattr__(self, key): return getattr(self.db, key)
        async def scalar(self, statement):
            nonlocal inserted
            if 'count(' in str(statement).lower() and not inserted:
                inserted = True
                await seed_owner(x.c)
            return await self.db.scalar(statement)
    @asynccontextmanager
    async def sessions():
        async with x.db.sessions() as db:
            yield SnapshotProxy(db)
    monkeypatch.setitem(app.dependency_overrides, get_supervision_sessions, lambda: sessions)
    response = await get(x, '/users')
    assert response.status_code == 200, response.text
    assert inserted and response.json()['total'] == response.json()['count'] == 3
    assert await x.c.fetchval('SELECT count(*) FROM public.users') == 4


@pytest.mark.asyncio
async def test_detail_audit_releases_the_snapshot_connection_before_writing(supervision, monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    x, d = supervision, supervision.data
    engine = create_async_engine(x.db.sessions.kw['bind'].url, pool_size=1, max_overflow=0, pool_timeout=.5)
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setitem(app.dependency_overrides, get_supervision_sessions, lambda: sessions)
        response = await get(x, f'/resources/bus-models/{d.model}')
        assert response.status_code == 200, response.text
        assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='supervision.detail_viewed' AND resource_id=$1", d.model) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_annual_context_detects_conflicting_gtfs_links_inside_its_legacy_source(supervision):
    x, d = supervision, supervision.data
    await x.c.execute('UPDATE public.gtfs_routes SET agency_id=$1 WHERE id=$2', d.other_agency, d.route)
    response = await get(x, f'/analyses/{d.analysis}')
    assert response.status_code == 200, response.text
    assert response.json()['agency_context_source'] == 'unknown'
    assert 'conflicting_agency_evidence' in response.json()['integrity_warnings']


@pytest.mark.asyncio
@pytest.mark.parametrize('params', [
    {'shift_ids': 'invalid', 'prediction_run_ids': {}, 'reference_prediction_run_ids': []},
    {'shift_ids': ['not-a-uuid'], 'prediction_run_ids': [None, 123], 'reference_prediction_run_ids': {'invalid': 'not-a-uuid'}},
])
async def test_malformed_legacy_reference_json_does_not_fail_or_repair_inspection(supervision, params):
    x, d = supervision, supervision.data
    payload = json.dumps(params)
    await x.c.execute('UPDATE public.optimization_runs SET input_params=$1,prediction_run_ids=$1 WHERE id=$2', payload, d.opt)
    response = await get(x, f'/runs/optimization/{d.opt}')
    assert response.status_code == 200, response.text
    assert json.loads(await x.c.fetchval('SELECT input_params FROM public.optimization_runs WHERE id=$1', d.opt)) == params


@pytest.mark.asyncio
async def test_saved_trip_results_are_available_even_if_legacy_summary_is_missing(supervision):
    x, d = supervision, supervision.data
    await x.c.execute('UPDATE public.prediction_runs SET summary=NULL WHERE id=$1', d.pred)
    await x.c.execute('INSERT INTO public.trip_predictions(prediction_run_id,trip_id,sequence_number,prediction_kwh) VALUES($1,$2,1,12.5)', d.pred, d.trip)
    detail = await get(x, f'/runs/prediction/{d.pred}')
    assert detail.status_code == 200, detail.text
    assert detail.json()['availability'] == 'available'
    assert float(detail.json()['results']['trip_predictions'][0]['prediction_kwh']) == 12.5
    listing = await get(x, '/runs', kind='prediction', status='completed')
    assert listing.json()['items'][0]['result_available'] is True


@pytest.mark.asyncio
async def test_repeated_parameters_and_detail_context_switches_are_rejected(supervision):
    x, d = supervision, supervision.data
    repeated = await x.client.get(BASE + '/runs', params=[('agency_id', str(d.agency)), ('agency_id', str(d.other_agency))], headers=x.auth)
    assert repeated.status_code == 422
    response = await get(x, f'/runs/prediction/{d.pred}', user_id=d.other)
    assert response.status_code == 422
    assert not await x.c.fetchval("SELECT EXISTS(SELECT FROM public.audit_events WHERE action='supervision.detail_viewed')")


@pytest.mark.asyncio
async def test_saved_programme_and_annual_snapshot_keep_unavailable_references(supervision):
    x, d = supervision, supervision.data
    missing_trip, missing_depot, missing_prediction = uuid4(), uuid4(), uuid4()
    await x.c.execute('UPDATE public.shifts SET programme=$1 WHERE id=$2', json.dumps({'version': 1, 'depot_id': str(missing_depot),
        'steps': [{'kind': 'service', 'trip_id': str(missing_trip)}], 'connections': [{'id': str(d.aux)}]}), d.shift)
    block = await get(x, f'/resources/shifts/{d.shift}')
    assert block.status_code == 200, block.text
    missing = [r for r in block.json()['references'] if not r['available']]
    assert {r['id'] for r in missing} == {str(missing_trip), str(missing_depot)}
    auxiliary = next(r for r in block.json()['references'] if r['id'] == str(d.aux))
    assert auxiliary['detail_url'] == BASE + f'/resources/auxiliary-trips/{d.aux}'
    await x.c.execute("UPDATE public.yearly_analysis SET features=features || $1::jsonb WHERE id=$2",
                      json.dumps({'energy_summary': {'scenarios': [{'prediction_run_id': str(missing_prediction)}]}}), d.analysis)
    annual = await get(x, f'/analyses/{d.analysis}')
    assert annual.status_code == 200, annual.text
    ref = next(r for r in annual.json()['references'] if r['id'] == str(missing_prediction))
    assert ref['available'] is False and ref['detail_url'] is None


@pytest.mark.asyncio
async def test_restored_history_floor_is_reported_without_hiding_surviving_saved_data(supervision):
    x, d = supervision, supervision.data
    floor = await x.c.fetchval('SELECT clock_timestamp()')
    await x.c.execute('UPDATE public.supervision_state SET activity_history_from=$1,security_history_from=$1,sessions_history_from=$1', floor)
    response = await get(x, '/events', **{'from': (floor-timedelta(days=1)).isoformat()})
    assert response.status_code == 200, response.text
    meta = response.json()['meta']
    assert datetime.fromisoformat(meta['activity_retained_from']) == floor
    assert datetime.fromisoformat(meta['security_retained_from']) == floor
    assert not meta['coverage_complete_for_requested_window']
    # A floor is a completeness boundary, not a command to hide restored rows.
    assert str(d.event) in [row['id'] for row in response.json()['items']]
    work = (await get(x, '/runs')).json()
    assert work['meta']['coverage']['saved_work']['current_records_only']
    assert work['meta']['coverage_complete_for_requested_window']


@pytest.mark.asyncio
async def test_current_display_labels_leave_login_and_event_snapshots_unchanged(supervision):
    x, d = supervision, supervision.data
    event = await x.c.fetchval("INSERT INTO public.audit_events(category,action,outcome,actor_kind,actor_user_id,actor_role,actor_agency_id,actor_agency_name,"
        "owner_user_id,resource_type,resource_id,resource_agency_id,resource_agency_name,deduplication_key) "
        "VALUES('activity','work.updated','succeeded','user',$1,'analyst',$2,'Historical actor agency',$3,'bus_model',$4,$2,'Historical work agency','labels-current') RETURNING id",
        d.owner, d.agency, d.other, d.model)
    session = await x.c.fetchval("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,role_at_login,expires_at) "
        "VALUES($1,$2,'Historical login agency','analyst',clock_timestamp()+interval '1 day') RETURNING id", d.owner, d.agency)
    before_event = await x.c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', event)
    before_session = await x.c.fetchrow('SELECT * FROM public.auth_sessions WHERE id=$1', session)
    listing = (await get(x, '/events', resource_id=d.model, action='work.updated')).json()
    assert listing['total'] == 1 and listing['count'] == 1
    row = listing['items'][0]
    assert row['actor_full_name'] == 'Name_100%'
    assert row['owner_user_id'] == str(d.other) and row['owner_full_name']
    assert row['resource_name'] == 'Saved model'
    assert row['actor_agency_name'] == 'Historical actor agency'
    assert row['resource_agency_name'] == 'Historical work agency'
    detail = (await get(x, f'/events/{event}')).json()
    assert all(detail[key] == row[key] for key in ('actor_full_name', 'actor_email', 'owner_full_name', 'owner_email', 'resource_name'))
    work = (await get(x, f'/resources/bus-models/{d.model}')).json()
    assert work['owner_full_name'] == 'Name_100%' and work['owner_email'] == row['actor_email']
    listed_work = (await get(x, '/resources/bus-models', user_id=d.owner)).json()['items'][0]
    assert listed_work['owner_full_name'] == work['owner_full_name']
    await x.c.execute("UPDATE public.users SET full_name='Renamed current user',email='renamed@example.invalid' WHERE id=$1", d.owner)
    await x.c.execute("UPDATE public.buses_models SET name='Renamed model' WHERE id=$1", d.model)
    renamed = (await get(x, '/events', resource_id=d.model, action='work.updated')).json()['items'][0]
    assert renamed['actor_full_name'] == 'Renamed current user' and renamed['actor_email'] == 'renamed@example.invalid'
    assert renamed['resource_name'] == 'Renamed model'
    sessions = (await get(x, '/sessions', user_id=d.owner)).json()['items']
    login_row = next(row for row in sessions if row['id'] == str(session))
    assert login_row['user_full_name'] == 'Renamed current user'
    assert login_row['user_email'] == 'renamed@example.invalid'
    assert login_row['agency_name_at_login'] == 'Historical login agency' and login_row['role_at_login'] == 'analyst'
    assert await x.c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', event) == before_event
    assert await x.c.fetchrow('SELECT * FROM public.auth_sessions WHERE id=$1', session) == before_session


@pytest.mark.asyncio
async def test_deleted_display_targets_keep_history_and_do_not_invent_actors(supervision):
    x, d = supervision, supervision.data
    agency, user = await seed_owner(x.c)
    model = await x.c.fetchval("INSERT INTO public.buses_models(user_id,name,specs) VALUES($1,'Disposable label','{}') RETURNING id", user)
    event = await x.c.fetchval("INSERT INTO public.audit_events(category,action,outcome,actor_kind,actor_user_id,actor_role,owner_user_id,resource_type,resource_id,deduplication_key) "
        "VALUES('activity','work.deleted','succeeded','user',$1,'analyst',$1,'bus_model',$2,'labels-deleted') RETURNING id", user, model)
    session = await x.c.fetchval("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,expires_at) "
        "VALUES($1,$2,'Deleted user login agency',clock_timestamp()+interval '1 day') RETURNING id", user, agency)
    before = await x.c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', event)
    await x.c.execute('DELETE FROM public.buses_models WHERE id=$1', model)
    await x.c.execute('DELETE FROM public.users WHERE id=$1', user)
    row = (await get(x, f'/events/{event}')).json()
    assert row['actor_user_id'] == row['owner_user_id'] == str(user) and row['resource_id'] == str(model)
    assert all(row[key] is None for key in ('actor_full_name', 'actor_email', 'owner_full_name', 'owner_email', 'resource_name'))
    login_row = (await get(x, '/sessions', user_id=user)).json()['items'][0]
    assert login_row['id'] == str(session) and login_row['user_full_name'] is login_row['user_email'] is None
    assert login_row['agency_name_at_login'] == 'Deleted user login agency'
    automatic = (await get(x, f'/events/{d.event}')).json()
    assert automatic['actor_kind'] == 'system' and automatic['actor_user_id'] is automatic['actor_full_name'] is None
    assert automatic['owner_full_name'] == 'Name_100%'
    assert await x.c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', event) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('resource_type,fixture_key,expected', [
    ('user', 'owner', 'Name_100%'), ('prediction_run', 'pred', 'Block'),
    ('optimization_run', 'opt', None), ('yearly_analysis', 'analysis', 'Annual'),
    ('bus_model', 'model', 'Saved model'), ('bus', 'bus', 'Bus'),
    ('depot', 'depot', 'Depot'), ('shift', 'shift', 'Block'),
    ('auxiliary_trip', 'aux', 'Depot transfer'), ('gtfs_trip', 'trip', None),
    ('gtfs_stop', 'stop', 'Saved stop'), ('gtfs_route', 'route', 'Long route name'),
])
async def test_resource_display_labels_use_public_names_without_rewriting_events(supervision, resource_type, fixture_key, expected):
    x, d = supervision, supervision.data
    await x.c.execute("UPDATE public.gtfs_routes SET route_short_name='',route_long_name='Long route name' WHERE id=$1", d.route)
    await x.c.execute("UPDATE public.gtfs_trips SET trip_headsign='Depot transfer' WHERE id=$1", d.aux)
    resource = getattr(d, fixture_key)
    event = await x.c.fetchval("INSERT INTO public.audit_events(category,action,outcome,actor_kind,resource_type,resource_id,deduplication_key) "
        "VALUES('activity','work.updated','succeeded','system',$1,$2,'labels-matrix') RETURNING id", resource_type, resource)
    before = await x.c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', event)
    detail = (await get(x, f'/events/{event}')).json()
    assert detail['resource_name'] == expected
    listing = (await get(x, '/events', resource_id=resource, action='work.updated')).json()
    assert listing['total'] == 1 and listing['count'] == 1
    assert listing['items'][0]['resource_name'] == expected
    assert detail['actor_user_id'] is detail['actor_full_name'] is None
    assert detail['resource_agency_id'] is detail['resource_agency_name'] is None
    assert CANARY not in json.dumps(detail)
    assert await x.c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', event) == before


@pytest.mark.asyncio
async def test_event_reference_availability_preserves_deleted_history_and_valid_targets(supervision):
    x, d = supervision, supervision.data
    before = await x.c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', d.event)
    body = (await get(x, f'/events/{d.event}')).json()
    missing = next(r for r in body['references'] if r['kind'] == 'bus-models')
    assert missing['available'] is False and missing['detail_url'] is None
    owner = next(r for r in body['references'] if r['kind'] == 'users')
    assert owner['available'] is True and owner['detail_url'] == f'{BASE}/users/{d.owner}'
    event = await x.c.fetchval("INSERT INTO public.audit_events(category,action,outcome,actor_kind,resource_type,resource_id,metadata,deduplication_key) "
        "VALUES('activity','simulation.submitted','succeeded','system','optimization_run',$1,$2,'event-references') RETURNING id", d.opt,
        json.dumps({'runs': [{'type': 'prediction_run', 'id': str(d.pred)}, {'type': 'prediction_run', 'id': str(d.pred)}]}))
    refs = (await get(x, f'/events/{event}')).json()['references']
    assert len(refs) == 2 and all(r['available'] for r in refs)
    assert {r['detail_url'] for r in refs} == {f'{BASE}/runs/optimization/{d.opt}', f'{BASE}/runs/prediction/{d.pred}'}
    # The old event remains byte-for-byte unchanged; only inspection observations append.
    assert await x.c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', d.event) == before


@pytest.mark.asyncio
async def test_event_reference_to_history_outside_retention_has_no_active_link(supervision):
    x = supervision
    old = await x.c.fetchval("INSERT INTO public.audit_events(category,action,outcome,actor_kind,occurred_at,deduplication_key) "
        "VALUES('activity','work.updated','succeeded','system',clock_timestamp()-interval '10000 days','old-reference') RETURNING id")
    event = await x.c.fetchval("INSERT INTO public.audit_events(category,action,outcome,actor_kind,resource_type,resource_id,deduplication_key) "
        "VALUES('activity','supervision.detail_viewed','succeeded','system','audit_event',$1,'reference-outside-history') RETURNING id", old)
    body = (await get(x, f'/events/{event}')).json()
    assert body['references'] == [{'kind': 'events', 'id': str(old), 'available': False, 'detail_url': None}]


@pytest.mark.asyncio
async def test_run_pages_keep_tied_ids_and_filter_before_pagination(supervision):
    x, d = supervision, supervision.data
    stamp = datetime(2020, 1, 2, tzinfo=timezone.utc)
    # IDs are unique per table. Both kinds may have the same timestamp AND UUID.
    await x.c.execute('UPDATE public.prediction_runs SET created_at=$1 WHERE id=$2', stamp, d.pred)
    ids = [d.pred, *(uuid4() for _ in range(22))]
    await x.c.executemany("""INSERT INTO public.optimization_runs
        (id,user_id,mode,input_params,status,agency_id_at_creation,agency_name_at_creation,created_at)
        VALUES ($1,$2,'battery_only','{}','completed',$3,'Saved label',$4)""",
        [(key, d.owner, d.agency if i % 2 else d.other_agency, stamp) for i, key in enumerate(ids)])
    period = {'from': stamp.isoformat(), 'to': (stamp + timedelta(seconds=1)).isoformat()}
    expected = sorted([(str(key), 'optimization') for key in ids] + [(str(d.pred), 'prediction')], reverse=True)
    for offset in (0, 20, 24, 100):
        response = await get(x, '/runs', skip=offset, limit=20, **period)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page['total'] == len(expected)
        assert [(row['id'], row['kind']) for row in page['items']] == expected[offset:offset+20]
    matching = sorted((str(key) for i, key in enumerate(ids) if i % 2), reverse=True)
    response = await get(x, '/runs', agency_id=d.agency, kind='optimization', status='completed',
                         agency_context_source='recorded', skip=3, **period)
    assert response.status_code == 200, response.text
    assert response.json()['total'] == len(matching)
    assert [row['id'] for row in response.json()['items']] == matching[3:]
    # The owner is the same in both tables, independent of the recorded agency.
    owned = await get(x, '/runs', user_id=d.owner, agency_id=d.agency, skip=2, **period)
    assert owned.status_code == 200, owned.text
    matching_keys = [key for key in expected if key[1] == 'prediction' or key[0] in matching]
    assert owned.json()['total'] == len(matching_keys)
    assert [(row['id'], row['kind']) for row in owned.json()['items']] == matching_keys[2:]
    # The optimization names one owner, but its saved shift belongs to another.
    disputed = uuid4()
    await x.c.execute("""INSERT INTO public.optimization_runs (id,user_id,mode,input_params,status,created_at)
        VALUES ($1,$2,'battery_only',$3,'completed',$4)""",
                      disputed, d.other, json.dumps({'shift_ids': [str(d.shift)]}), stamp)
    for owner, count in [(d.owner, len(expected)), (d.other, 0)]:
        response = await get(x, '/runs', user_id=owner, limit=50, **period)
        assert response.status_code == 200, response.text
        assert response.json()['total'] == count
        assert str(disputed) not in [row['id'] for row in response.json()['items']]

    # Resolve several batches before applying the second-page offset.
    from app.services import supervision_runs
    original = supervision_runs.runs_owned_by
    batches = []

    def bounded_owners(kind, user, ids):
        batches.append(len(ids))
        return original(kind, user, ids)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(supervision_runs, 'CONTEXT_BATCH_SIZE', 5)
        patch.setattr(supervision_runs, 'runs_owned_by', bounded_owners)
        page = await get(x, '/runs', user_id=d.owner, kind='optimization', status='completed', skip=20, **period)
    assert page.status_code == 200, page.text
    assert page.json()['total'] == len(ids)
    assert [row['id'] for row in page.json()['items']] == sorted(map(str, ids), reverse=True)[20:]
    assert max(batches) <= 5 and len(batches) > 1


@pytest.mark.asyncio
async def test_auxiliary_pages_filter_candidates_before_offset(supervision, monkeypatch):
    from app.services import supervision as service
    x, d = supervision, supervision.data
    monkeypatch.setattr(service, 'CONTEXT_BATCH_SIZE', 5)
    owners = {}
    for i in range(26):
        rid = uuid4()
        owner = d.other if i % 6 == 0 else d.owner
        await x.c.execute("""INSERT INTO public.gtfs_trips (id,route_id,service_id,gtfs_service_id,trip_id,status)
            SELECT $1,route_id,service_id,gtfs_service_id,$2,'transfer' FROM public.gtfs_trips WHERE id=$3""",
                          rid, str(rid), d.aux)
        await x.c.execute("""INSERT INTO public.elevation_profile_jobs(trip_id,payload,output_object_name)
            VALUES($1,$2,'local')""", rid, json.dumps({'owner_user_id': str(owner)}))
        owners[rid] = owner
    owners[d.aux] = d.owner
    expected = sorted((str(rid) for rid, owner in owners.items() if owner == d.owner), reverse=True)
    for offset in (0, 20, 100):
        page = await get(x, '/resources/auxiliary-trips', user_id=d.owner, agency_id=d.agency, skip=offset)
        assert page.status_code == 200, page.text
        assert page.json()['total'] == len(expected)
        assert [row['id'] for row in page.json()['items']] == expected[offset:offset + 20]
    unfiltered = await get(x, '/resources/auxiliary-trips', limit=50)
    assert unfiltered.json()['total'] == len(owners)
    assert str(d.trip) not in [item['id'] for item in unfiltered.json()['items']]
    assert (await get(x, f'/resources/auxiliary-trips/{d.trip}')).status_code == 404
