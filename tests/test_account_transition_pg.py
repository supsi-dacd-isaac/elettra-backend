import asyncpg
import pytest
from main import validate_elevation_jobs_schema
from app.core.workspaces import validate_account_transition
from test_workspace_api_pg import active, lifecycle, database, ROOT, RUNTIME
from test_auth_sessions_pg import login

MIGRATION = ROOT/'db/migrations/023_workspace_account_transition.sql'
HISTORY = ROOT/'db/migrations/024_workspace_historical_access.sql'
OUTBOX = ROOT/'db/migrations/025_workspace_elevation_outbox.sql'


@pytest.mark.asyncio
async def test_cutover_preserves_work_and_sessions_and_blocks_unsafe_rollback(active):
    x = active
    from app.services.workspace_backfill import checkpoint
    model = await x.c.fetchval("INSERT INTO public.buses_models(name,user_id) VALUES('Historic model',$1) RETURNING id", x.user)
    bus = await x.c.fetchval("INSERT INTO public.buses(name,user_id,bus_model_id) VALUES('Historic bus',$1,$2) RETURNING id", x.user, model)
    await checkpoint(x.db.admin_sessions, apply=True)
    before = await x.c.fetchrow('SELECT id,email,password_hash,role,company_id FROM public.users WHERE id=$1',x.user)
    await x.c.execute(MIGRATION.read_text())
    await x.c.execute(MIGRATION.read_text())
    await x.c.execute(HISTORY.read_text())
    assert before == await x.c.fetchrow('SELECT id,email,password_hash,role,company_id FROM public.users WHERE id=$1',x.user)
    assert await x.c.fetchval('SELECT user_id FROM public.buses WHERE id=$1',bus) == x.user
    assert await x.c.fetchval('SELECT state FROM public.email_verification_accounts WHERE user_id=$1',x.other_user) == 'legacy_active'
    await x.c.execute(f'GRANT elettra_verification_api TO {RUNTIME}')
    assert (await x.client.get('/auth/me',headers=x.auth)).status_code == 200
    assert (await login(x)).status_code == 200
    second = await x.client.post('/api/v1/workspaces',headers=x.auth,json={'agency_id':str(x.other_agency)})
    assert second.status_code == 200
    for workspace, expected in ((str(x.initial), 200), (second.json()['id'], 404)):
        result = await x.client.get(f'/api/v1/user/buses/{bus}', headers={**x.auth, 'X-Workspace-ID': workspace})
        assert result.status_code == expected
        if expected == 200:
            assert result.json()['name'] == 'Historic bus' and result.json()['bus_model_id'] == str(model)
    with pytest.raises((asyncpg.ForeignKeyViolationError, asyncpg.RestrictViolationError)):
        await x.c.execute('DELETE FROM public.gtfs_agencies WHERE id=$1',x.agency)
    async with x.db.sessions() as db:
        await validate_account_transition(db,enabled=True)
        with pytest.raises(RuntimeError,match='workspace-aware'):
            await validate_account_transition(db,enabled=False)
    assert await x.c.fetchval('SELECT count(*) FROM public.personal_workspaces WHERE owner_user_id=$1',x.user) == 2


@pytest.mark.asyncio
async def test_incomplete_backfill_refuses_cutover_without_mutation(active):
    x = active
    await x.c.execute('DELETE FROM public.personal_workspaces WHERE id=$1',x.foreign)
    with pytest.raises(asyncpg.RaiseError,match='Initial workspaces missing'):
        await x.c.execute(MIGRATION.read_text())
    await x.c.execute('ROLLBACK')
    assert await x.c.fetchval("""SELECT count(*) FROM pg_constraint WHERE conname='users_gtfs_agencies_id_fkey'""") == 1
    assert not await x.c.fetchval('SELECT state FROM public.email_verification_accounts WHERE user_id=$1',x.other_user)


@pytest.mark.asyncio
async def test_final_schema_preserves_elevation_cleanup_after_trip_deletion(active):
    x = active
    # Migration 022 introduced a workspace FK that the deployed worker rejects.
    async with x.db.admin_sessions() as db:
        with pytest.raises(RuntimeError, match='migration 025'):
            await validate_elevation_jobs_schema(db)
    original = await x.c.fetchrow("""INSERT INTO public.elevation_profile_cleanup_jobs(trip_id,payload)
        VALUES(gen_random_uuid(),'{}') RETURNING *""")
    await x.c.execute(OUTBOX.read_text())
    await x.c.execute(OUTBOX.read_text())
    assert await x.c.fetchrow('SELECT * FROM public.elevation_profile_cleanup_jobs WHERE id=$1', original['id']) == original
    assert not await x.c.fetchval("""SELECT EXISTS (SELECT FROM pg_constraint
        WHERE conrelid='public.elevation_profile_cleanup_jobs'::regclass AND contype='f')""")
    async with x.db.admin_sessions() as db:
        await validate_elevation_jobs_schema(db)
    # Add an unexpected trip FK to the empty queue to verify the startup guard.
    await x.c.execute('DELETE FROM public.elevation_profile_cleanup_jobs WHERE id=$1', original['id'])
    await x.c.execute("""ALTER TABLE public.elevation_profile_cleanup_jobs
        ADD FOREIGN KEY (trip_id) REFERENCES public.gtfs_trips(id) ON DELETE CASCADE""")
    async with x.db.admin_sessions() as db:
        with pytest.raises(RuntimeError, match='outbox must survive trip deletion'):
            await validate_elevation_jobs_schema(db)


@pytest.mark.asyncio
async def test_final_runtime_probes_with_combined_restricted_api_principal(active):
    from app.core.supervision_schema import validate_supervision_schema
    from app.core.workspace_storage import validate_workspace_storage
    from app.core.workspaces import validate_workspace_policies

    x = active
    await x.c.execute(MIGRATION.read_text())
    await x.c.execute(HISTORY.read_text())
    await x.c.execute(f'GRANT elettra_verification_api,elettra_recovery_api TO {RUNTIME}')
    async with x.db.sessions() as db:
        await validate_account_transition(db, enabled=True, require_final=True)
        await validate_supervision_schema(db, password_recovery_enabled=True, email_verification_enabled=True)
        await validate_workspace_storage(db, principal='api')
        await validate_workspace_policies(db)


@pytest.mark.asyncio
async def test_original_workspace_preserves_legacy_reader_sets_and_result_payload(active, tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from uuid import uuid4
    from scripts.workspace_visibility import run as verify_inventory
    from app.services.workspace_backfill import checkpoint, ownership_query
    from sqlalchemy import text
    from app.core.workspaces import WorkspaceContext, bind_workspace, validate_workspace_policies
    from test_supervision_schema_pg import seed_owner
    from test_workspace_preflight_pg import seed, assess

    x = active
    agency, user, model, bus, shift, analysis, optimization, prediction = await seed(x.c)
    _, colleague = await seed_owner(x.c)
    await x.c.execute('UPDATE users SET company_id=$1 WHERE id=$2', agency, colleague)
    foreign_model = await x.c.fetchval("INSERT INTO buses_models(name,user_id) VALUES('Separate model',$1) RETURNING id", colleague)
    foreign_bus = await x.c.fetchval("INSERT INTO buses(name,user_id,bus_model_id) VALUES('Old bus',$1,$2) RETURNING id", user, foreign_model)
    bare_bus = await x.c.fetchval("INSERT INTO buses(name,user_id) VALUES('Model optional',$1) RETURNING id", user)
    summary = json.dumps({'vecto_auxiliary': {'release_id': 'local-model'}, 'energy_kwh': 14})
    await x.c.execute('UPDATE prediction_runs SET summary=$2::jsonb WHERE id=$1', prediction, summary)
    await x.c.execute("UPDATE yearly_analysis SET features=features || $2::jsonb WHERE id=$1", analysis,
                      json.dumps({'results': {'shift_ids': [str(shift)]}}))
    await x.c.execute('UPDATE optimization_runs SET results=$2::jsonb WHERE id=$1', optimization,
                      json.dumps({'charging_stations': [{'stop_id': str(uuid4())}]}))
    # A colleague once referenced this shift. Their run was inaccessible to
    # both users. It cannot supply a second owner for the original valid run.
    invalid_run = await x.c.fetchval("""INSERT INTO prediction_runs(user_id,shift_id,bus_model_id,model_name,external_temp_celsius)
        VALUES($1,$2,$3,'legacy',10) RETURNING id""", colleague, shift, foreign_model)
    route = await x.c.fetchval("INSERT INTO gtfs_routes(route_id,agency_id) VALUES('Other agency',$1) RETURNING id",x.other_agency)
    calendar = await x.c.fetchval("""INSERT INTO gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,
        friday,saturday,sunday,start_date,end_date) VALUES('historical',1,1,1,1,1,0,0,'2020-01-01','2030-01-01') RETURNING id""")
    trip = await x.c.fetchval("""INSERT INTO gtfs_trips(route_id,service_id,gtfs_service_id,trip_id)
        VALUES($1,$2,'historical','foreign-schedule') RETURNING id""",route,calendar)
    child = await x.c.fetchval("""INSERT INTO trip_predictions(prediction_run_id,trip_id,sequence_number,prediction_kwh)
        VALUES($1,$2,1,14) RETURNING id""",prediction,trip)
    _, report = await assess(x.c)
    assert next(r for r in report['resources'] if r['id']==str(shift))['candidate_owner'] == str(user)
    await x.c.execute(f'GRANT SELECT ON public.buses_models,public.buses,public.shifts,public.prediction_runs,'
                      f'public.optimization_runs,public.yearly_analysis,public.gtfs_routes,public.gtfs_trips,'
                      f'public.elevation_profile_jobs,public.shifts_structures,public.trip_predictions,public.gtfs_stops_times,'
                      f'public.gtfs_stops,public.yearly_analysis_weather_revisions TO {RUNTIME}')
    await x.c.execute(f'GRANT UPDATE(name) ON public.buses TO {RUNTIME}')

    async def visible(owner, company, workspace=None):
        async with x.db.sessions() as db:
            if workspace:
                await bind_workspace(db, WorkspaceContext(workspace, owner, company))
            return {kind: set(await db.scalars(ownership_query(kind, owner, company)[1]))
                    for kind in ('model', 'bus', 'shift', 'prediction', 'optimization', 'analysis')}

    digest_file = tmp_path / 'readers.json'
    monkeypatch.setenv('WORKSPACE_VISIBILITY_DATABASE_URL', x.db.sessions.kw['bind'].url.render_as_string(hide_password=False))
    assert await verify_inventory(SimpleNamespace(capture=digest_file, compare=None)) == 0
    before = {owner: await visible(owner, agency) for owner in (user, colleague)}
    assert before[user]['prediction'] == {prediction}
    assert invalid_run not in before[colleague]['prediction']
    await checkpoint(x.db.admin_sessions, apply=True)
    await x.c.execute(MIGRATION.read_text())
    await x.c.execute(HISTORY.read_text())

    initial = await x.c.fetchval('SELECT id FROM personal_workspaces WHERE owner_user_id=$1',user)
    other = await x.c.fetchval('SELECT id FROM personal_workspaces WHERE owner_user_id=$1',colleague)
    second = await x.c.fetchval('INSERT INTO personal_workspaces(owner_user_id,agency_id) VALUES($1,$2) RETURNING id',user,x.other_agency)
    assert await visible(user,agency,initial) == before[user]
    assert await visible(colleague,agency,other) == before[colleague]
    assert not any((await visible(user,x.other_agency,second)).values())
    assert await verify_inventory(SimpleNamespace(capture=None, compare=digest_file)) == 0
    baseline = json.loads(digest_file.read_text())
    baseline['accounts'][str(user)]['records']['prediction']['sha256'] = '0' * 64
    digest_file.write_text(json.dumps(baseline))
    assert await verify_inventory(SimpleNamespace(capture=None, compare=digest_file)) == 1
    async with x.db.sessions() as db:
        await validate_workspace_policies(db)
        await bind_workspace(db, WorkspaceContext(initial,user,agency))
        assert await db.scalar(text('SELECT id FROM trip_predictions WHERE id=:id'), {'id':child}) == child
        assert await db.scalar(text('SELECT id FROM gtfs_trips WHERE id=:id'), {'id':trip}) is None
        for target, expected in ((bare_bus,1),(foreign_bus,0)):
            result = await db.execute(text("UPDATE buses SET name='Updated historic bus' WHERE id=:id"), {'id':target})
            assert result.rowcount == expected
        await db.commit()
    async with x.db.sessions() as db:
        await bind_workspace(db, WorkspaceContext(second,user,x.other_agency))
        assert await db.scalar(text('SELECT id FROM trip_predictions WHERE id=:id'), {'id':child}) is None
    assert json.loads(await x.c.fetchval('SELECT summary::text FROM prediction_runs WHERE id=$1',prediction)) == json.loads(summary)
    await x.c.execute(HISTORY.read_text())
    assert await visible(user,agency,initial) == before[user]
