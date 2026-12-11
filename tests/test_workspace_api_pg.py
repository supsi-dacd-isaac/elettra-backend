import asyncio

import pytest
import pytest_asyncio

from app.core.config import get_cached_settings
from test_auth_sessions_pg import headers, lifecycle, login
from test_supervision_schema_pg import database, seed_owner, ROOT, RUNTIME

BASE = '/api/v1/workspaces'


@pytest_asyncio.fixture
async def active(lifecycle, monkeypatch):
    x = lifecycle
    for name in ('017_password_recovery','018_email_verification','019_personal_workspaces','020_workspace_backfill_decisions','021_workspace_operations','022_workspace_simulations'):
        await x.c.execute((ROOT/'db/migrations'/f'{name}.sql').read_text())
    await x.c.execute(f'GRANT elettra_workspace_api TO {RUNTIME}')
    x.initial = await x.c.fetchval('INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2) RETURNING id', x.user,x.agency)
    x.other_agency, x.other_user = await seed_owner(x.c)
    x.foreign = await x.c.fetchval('INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2) RETURNING id',x.other_user,x.other_agency)
    monkeypatch.setattr(get_cached_settings(), 'personal_workspaces_enabled', True)
    x.auth = headers(await login(x))
    return x


@pytest.mark.asyncio
async def test_settings_concurrency_explicit_tabs_and_foreign_workspaces(active):
    x = active
    async def add():
        return await x.client.post(BASE,headers=x.auth,json={'agency_id':str(x.other_agency)})
    responses = await asyncio.gather(add(), add())
    assert [r.status_code for r in responses] == [200,200]
    second = responses[0].json()['id']
    assert second == responses[1].json()['id'] and second != str(x.foreign)
    assert (await x.client.put(f'{BASE}/preference/{second}',headers=x.auth)).status_code == 204
    records = (await x.client.get(BASE,headers=x.auth)).json()
    assert len(records['workspaces']) == 2 and records['default_workspace_id'] == second
    for ws in [str(x.initial),second]:
        assert (await x.client.get(BASE+'/current',headers={**x.auth,'X-Workspace-ID':ws})).json()['id'] == ws
    assert (await x.client.get(BASE+'/current',headers=x.auth)).status_code == 422
    assert (await x.client.get(BASE+'/current',headers={**x.auth,'X-Workspace-ID':str(x.foreign)})).status_code == 404
    assert (await x.client.put(f'{BASE}/preference/{x.foreign}',headers=x.auth)).status_code == 404
    assert await x.c.fetchval('SELECT company_id FROM public.users WHERE id=$1',x.user) == x.agency


@pytest.mark.asyncio
async def test_admin_scope_stays_with_assigned_company(active):
    x = active
    await x.c.execute("UPDATE public.users SET role='admin' WHERE id=$1", x.user)
    auth = headers(await login(x))
    second = (await x.client.post(BASE,headers=auth,json={'agency_id':str(x.other_agency)})).json()['id']
    response = await x.client.get('/api/v1/agency/users/',headers={**auth,'X-Workspace-ID':second})
    assert response.status_code == 200
    assert {r['id'] for r in response.json()} == {str(x.user)}


@pytest.mark.asyncio
async def test_legacy_bus_keeps_its_identity_in_initial_workspace_only(active):
    from app.services.workspace_backfill import checkpoint
    x=active
    foreign_model = await x.c.fetchval("INSERT INTO public.buses_models(name,user_id) VALUES('Other model',$1) RETURNING id",x.other_user)
    bus = await x.c.fetchval("INSERT INTO public.buses(name,user_id,bus_model_id) VALUES('Historic',$1,$2) RETURNING id",x.user,foreign_model)
    await checkpoint(x.db.admin_sessions, apply=True)
    other = (await x.client.post(BASE, headers=x.auth, json={'agency_id':str(x.other_agency)})).json()['id']
    for workspace, visible in [(x.initial,True),(other,False)]:
        h = {**x.auth,'X-Workspace-ID':str(workspace)}
        listed = await x.client.get('/api/v1/user/buses/',headers=h)
        assert listed.status_code == 200, listed.text
        assert (str(bus) in {r['id'] for r in listed.json()}) == visible
        detail = await x.client.get(f'/api/v1/user/buses/{bus}',headers=h)
        assert detail.status_code == (200 if visible else 404)
        if visible:
            assert detail.json()['bus_model_id'] == str(foreign_model)
        assert (await x.client.get(f'/api/v1/user/bus-models/{foreign_model}',headers=h)).status_code == 404
    assert (await x.client.get('/api/v1/user/buses/',headers=x.auth)).status_code == 422


@pytest.mark.asyncio
async def test_workspace_writes_and_names_are_separate_after_commit(active):
    x=active
    await x.c.execute(f'GRANT INSERT,UPDATE,DELETE ON public.buses TO {RUNTIME}')
    other=(await x.client.post(BASE,headers=x.auth,json={'agency_id':str(x.other_agency)})).json()['id']
    ids=[]
    for ws in [str(x.initial),other]:
        h={**x.auth,'X-Workspace-ID':ws}
        resp=await x.client.post('/api/v1/user/buses/',headers=h,json={'name':'Fleet 1','user_id':str(x.user),'specs':{}})
        assert resp.status_code==200,resp.text
        ids.append(resp.json()['id'])
        assert [v['id'] for v in (await x.client.get('/api/v1/user/buses/',headers=h)).json()]==[ids[-1]]
    h={**x.auth,'X-Workspace-ID':other}
    assert (await x.client.put('/api/v1/user/buses/'+ids[0],headers=h,json={'name':'Wrong tab'})).status_code==404


@pytest.mark.asyncio
async def test_private_auxiliary_trip_and_depot_cannot_cross_company_tabs(active):
    from sqlalchemy import text
    from app.core.workspaces import WorkspaceContext, bind_workspace
    x = active
    await x.c.execute((ROOT/'db/migrations/025_workspace_elevation_outbox.sql').read_text())
    second = (await x.client.post(BASE, headers=x.auth, json={'agency_id':str(x.other_agency)})).json()['id']
    route = await x.c.fetchval("INSERT INTO public.gtfs_routes(route_id,agency_id) VALUES('line',$1) RETURNING id",x.agency)
    calendar = await x.c.fetchval("""INSERT INTO public.gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,
        friday,saturday,sunday,start_date,end_date) VALUES('service',1,1,1,1,1,0,0,'2020-01-01','2030-01-01') RETURNING id""")
    await x.c.execute(f'GRANT SELECT,INSERT ON public.gtfs_trips,public.gtfs_stops,public.depots,public.gtfs_stops_times,public.elevation_profile_jobs,public.elevation_profile_cleanup_jobs TO {RUNTIME}')
    await x.c.execute(f'GRANT SELECT ON public.gtfs_routes TO {RUNTIME}')
    async with x.db.sessions() as db:
        await bind_workspace(db,WorkspaceContext(x.initial,x.user,x.agency))
        stop = await db.scalar(text("INSERT INTO public.gtfs_stops(stop_id) VALUES('private') RETURNING id"))
        await db.execute(text("INSERT INTO public.depots(name,user_id,stop_id) VALUES('Place',:owner,:stop)"),{'owner':x.user,'stop':stop})
        trip = await db.scalar(text("""INSERT INTO public.gtfs_trips(route_id,service_id,gtfs_service_id,trip_id,status)
            VALUES(:route,:calendar,'service','private','depot') RETURNING id"""),{'route':route,'calendar':calendar})
        await db.execute(text('INSERT INTO public.gtfs_stops_times(trip_id,stop_id,stop_sequence) VALUES(:trip,:stop,1)'),dict(trip=trip,stop=stop))
        await db.execute(text("""INSERT INTO public.elevation_profile_jobs(trip_id,payload,output_object_name)
            VALUES(:trip,jsonb_build_object('owner_user_id',cast(:owner AS text)),'synthetic')"""),dict(trip=trip,owner=str(x.user)))
        cleanup_workspace = await db.scalar(text("""INSERT INTO public.elevation_profile_cleanup_jobs(trip_id,payload)
            VALUES(:trip,'{}') RETURNING personal_workspace_id"""), {'trip':trip})
        assert cleanup_workspace == x.initial
        await db.commit()
        assert await db.scalar(text('SELECT count(*) FROM depots')) == 1
    async with x.db.sessions() as db:
        from uuid import UUID
        await bind_workspace(db,WorkspaceContext(UUID(second),x.user,x.other_agency))
        for table in ('depots','gtfs_stops','gtfs_trips','gtfs_stops_times','elevation_profile_jobs','elevation_profile_cleanup_jobs'):
            assert await db.scalar(text('SELECT count(*) FROM public.'+table)) == 0
    await x.c.execute('DELETE FROM public.gtfs_stops_times WHERE trip_id=$1',trip)
    await x.c.execute('DELETE FROM public.gtfs_trips WHERE id=$1',trip)
    assert await x.c.fetchval('SELECT personal_workspace_id FROM public.elevation_profile_cleanup_jobs WHERE trip_id=$1',trip) == x.initial


@pytest.mark.asyncio
async def test_workspace_readiness_and_unscoped_readonly_inventory(active):
    from sqlalchemy import text
    from app.core.workspaces import validate_workspace_policies
    from app.services.workspace_preflight import SOURCE_TABLES, collect, PreflightIncomplete
    x = active
    tables = ', '.join('public.' + name for name in SOURCE_TABLES)
    await x.c.execute(f'GRANT SELECT ON {tables} TO {RUNTIME}')
    async with x.db.sessions() as db:
        await validate_workspace_policies(db)
        await db.rollback()
        await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
        connection = (await (await db.connection()).get_raw_connection()).driver_connection
        await collect(connection)
        await connection.fetchval("SELECT set_config('elettra.workspace_id',$1,true)", str(x.initial))
        with pytest.raises(PreflightIncomplete):
            await collect(connection)
    async with x.db.admin_sessions() as db:
        with pytest.raises(RuntimeError, match='row policies'):
            await validate_workspace_policies(db)
    await x.c.execute('ALTER POLICY ws_unscoped ON public.optimization_runs USING (true)')
    async with x.db.sessions() as db:
        with pytest.raises(RuntimeError, match='row policies'):
            await validate_workspace_policies(db)


@pytest.mark.asyncio
async def test_historical_shift_catalog_uses_agency_routes_after_adding_a_workspace(active):
    from unittest.mock import AsyncMock
    from sqlalchemy import text
    from sqlalchemy.dialects import postgresql
    from app.core.workspaces import WorkspaceContext, bind_workspace
    from app.services.gtfs_datasets import list_datasets
    from app.services.workspace_backfill import checkpoint

    x = active
    await x.c.execute(f"GRANT elettra_verification_api TO {RUNTIME}")
    await x.c.execute(f"""GRANT SELECT ON public.shifts, public.shifts_structures, public.gtfs_trips,
        public.gtfs_routes, public.gtfs_calendar, public.elevation_profile_jobs TO {RUNTIME}""")
    service = await x.c.fetchval("""INSERT INTO public.gtfs_calendar
        (service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date)
        VALUES ('weekday',1,1,1,1,1,0,0,'2026-01-01','2026-12-31') RETURNING id""")
    route = await x.c.fetchval("INSERT INTO public.gtfs_routes(route_id,agency_id) VALUES ('home',$1) RETURNING id", x.agency)
    trip = await x.c.fetchval("""INSERT INTO public.gtfs_trips(route_id,service_id,gtfs_service_id,trip_id)
        VALUES ($1,$2,'weekday','home-trip') RETURNING id""", route, service)
    bus = await x.c.fetchval("INSERT INTO public.buses(name,user_id) VALUES ('Historic bus',$1) RETURNING id", x.user)
    shift = await x.c.fetchval("INSERT INTO public.shifts(name,bus_id) VALUES ('Historic block',$1) RETURNING id", bus)
    await x.c.execute("INSERT INTO public.shifts_structures(trip_id,shift_id,sequence_number) VALUES ($1,$2,1)", trip, shift)
    await checkpoint(x.db.admin_sessions, apply=True)
    for migration in ('023_workspace_account_transition', '024_workspace_historical_access',
                      '025_workspace_elevation_outbox', '026_gtfs_trips_route_index'):
        await x.c.execute((ROOT / 'db/migrations' / f'{migration}.sql').read_text())
    added = await x.client.post(BASE, headers=x.auth, json={'agency_id':str(x.other_agency)})
    assert added.status_code == 200, added.text
    for workspace, expected in ((x.initial, [str(shift)]), (added.json()['id'], [])):
        result = await x.client.get('/api/v1/user/shifts/', headers={**x.auth, 'X-Workspace-ID':str(workspace)})
        assert result.status_code == 200, result.text
        assert [item['id'] for item in result.json()['items']] == expected
        if expected:
            assert result.json()['items'][0]['gtfs_datasets'][0]['valid_to'] == '2026-12-31'

    # One route used by this account, many unrelated trips across the rest of the feed.
    await x.c.execute("""WITH other_routes AS (
        INSERT INTO public.gtfs_routes(route_id,agency_id)
        SELECT 'other-' || n, $1 FROM generate_series(1,200) n RETURNING id, route_id
    ) INSERT INTO public.gtfs_trips(route_id,service_id,gtfs_service_id,trip_id)
      SELECT id, $2, 'weekday', route_id || '-' || n FROM other_routes CROSS JOIN generate_series(1,50) n""",
        x.other_agency, service)
    await x.c.execute("ANALYZE public.gtfs_routes; ANALYZE public.gtfs_trips")
    capture = AsyncMock()
    capture.execute.return_value = []
    await list_datasets(capture, x.agency)
    query = capture.execute.call_args.args[0].compile(dialect=postgresql.dialect(), compile_kwargs={'literal_binds':True})
    async with x.db.sessions() as db:
        await bind_workspace(db, WorkspaceContext(x.initial, x.user, x.agency))
        plan = (await db.execute(text('EXPLAIN ' + str(query)))).scalars().all()
        assert any('gtfs_trips_route_id_idx' in line for line in plan), '\n'.join(plan)
