"""Removal storage gates on the existing explicitly disposable PostgreSQL fixture."""
import asyncio
import os
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.workspaces import WorkspaceContext, bind_workspace
from app.core.workspace_storage import validate_workspace_storage
from app.services.recovery_crypto import binding
from app.services.verification_crypto import credential_binding
from app.services.recovery_worker import user_snapshot
from test_email_verification_mail import verification_settings
from test_workspace_api_pg import active, lifecycle, database
from test_supervision_schema_pg import ROOT, RUNTIME, disposable_dsn


MIGRATION = ROOT / 'db/migrations/027_workspace_removal.sql'


@pytest_asyncio.fixture
async def removal(active):
    x = active
    for migration in ('023_workspace_account_transition', '024_workspace_historical_access', '025_workspace_elevation_outbox', '026_gtfs_trips_route_index'):
        await x.c.execute((ROOT / 'db/migrations' / (migration + '.sql')).read_text())
    x.second = await x.c.fetchval(
        'INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2) RETURNING id',
        x.user, x.other_agency)
    await x.c.execute(MIGRATION.read_text())
    await x.c.execute(f'GRANT elettra_workspace_remover,elettra_verification_api TO {RUNTIME}')
    return x


async def remove(x, workspace):
    async with x.db.sessions() as session, session.begin():
        return await session.scalar(text('SELECT public.ws_remove_empty_workspace(:owner,:workspace)'),
                                    {'owner': x.user, 'workspace': workspace})


async def blockers(x, workspace):
    return await x.c.fetchval('SELECT public.ws_removal_blockers($1,$2)', x.user, workspace)


async def connection():
    return await asyncpg.connect(disposable_dsn(os.environ['SUPERVISION_TEST_DATABASE_URL']))


async def set_context(c, x, workspace):
    agency = x.agency if workspace == x.initial else x.other_agency
    await c.execute("SELECT set_config('elettra.workspace_id',$1,true),"
                    "set_config('elettra.workspace_owner',$2,true),set_config('elettra.workspace_agency',$3,true)",
                    str(workspace), str(x.user), str(agency))


async def insert_resource(c, x, kind, workspace):
    """Create supported resources through their normal database stamping triggers."""
    await set_context(c, x, workspace)
    if kind in ('buses_models', 'buses', 'depots'):
        return await c.fetchval(f"INSERT INTO public.{kind}(name,user_id) VALUES('Example',$1) RETURNING id", x.user)
    if kind == 'shifts':
        return await c.fetchval("INSERT INTO public.shifts(name) VALUES('Example') RETURNING id")
    if kind == 'gtfs_stops':
        return await c.fetchval("INSERT INTO public.gtfs_stops(stop_id) VALUES('private') RETURNING id")
    if kind == 'gtfs_trips':
        agency = x.agency if workspace == x.initial else x.other_agency
        route = await c.fetchval("INSERT INTO public.gtfs_routes(route_id,agency_id) VALUES('line',$1) RETURNING id", agency)
        calendar = await c.fetchval("INSERT INTO public.gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,"
                                    "friday,saturday,sunday,start_date,end_date)"
                                    " VALUES('service',1,1,1,1,1,0,0,'2020-01-01','2030-01-01') RETURNING id")
        return await c.fetchval("INSERT INTO public.gtfs_trips(route_id,service_id,gtfs_service_id,trip_id,status)"
                                " VALUES($1,$2,'auxiliary','private','depot') RETURNING id", route, calendar)
    if kind == 'optimization_runs':
        return await c.fetchval("INSERT INTO public.optimization_runs(user_id,mode,input_params)"
                                " VALUES($1,'battery_only','{}') RETURNING id", x.user)
    if kind == 'yearly_analysis':
        return await c.fetchval("INSERT INTO public.yearly_analysis(name,features)"
                                " VALUES('Example',jsonb_build_object('_owner_user_id',$1::text)) RETURNING id", str(x.user))
    if kind == 'yearly_analysis_weather_revisions':
        analysis = await insert_resource(c, x, 'yearly_analysis', workspace)
        return await c.fetchval("INSERT INTO public.yearly_analysis_weather_revisions(yearly_analysis_id,previous_features)"
                                " VALUES($1,'{}') RETURNING id", analysis)
    if kind == 'prediction_runs':
        model = await insert_resource(c, x, 'buses_models', workspace)
        shift = await insert_resource(c, x, 'shifts', workspace)
        return await c.fetchval("INSERT INTO public.prediction_runs(user_id,shift_id,bus_model_id,model_name,external_temp_celsius)"
                                " VALUES($1,$2,$3,'Example',10) RETURNING id", x.user, shift, model)
    raise AssertionError(kind)


async def insert_cleanup(c, x, status='pending'):
    trip = await insert_resource(c, x, 'gtfs_trips', x.initial)
    job = await c.fetchval("INSERT INTO public.elevation_profile_cleanup_jobs(trip_id,payload,status)"
                           " VALUES($1,'{}',$2) RETURNING id", trip, status)
    await c.execute("DELETE FROM public.gtfs_trips WHERE id=$1", trip)
    return job


@pytest.mark.asyncio
async def test_migration_preserves_runtime_probes_and_withholds_direct_delete(removal):
    x = removal
    async with x.db.sessions() as session:
        await validate_workspace_storage(session, principal='api')
    assert not await x.c.fetchval("SELECT has_table_privilege($1,'public.personal_workspaces','DELETE')", RUNTIME)
    assert not await x.c.fetchval("SELECT has_table_privilege($1,'public.workspace_account_security','UPDATE')", RUNTIME)
    assert not await x.c.fetchval("SELECT has_table_privilege('elettra_workspace_api','public.workspace_account_security','SELECT')")
    assert not await x.c.fetchval("SELECT has_function_privilege('elettra_workspace_api',"
                                 "'public.ws_remove_empty_workspace(uuid,uuid)','EXECUTE')")
    assert await x.c.fetchval("SELECT count(*) FROM pg_constraint WHERE conrelid="
                             "'public.elevation_profile_cleanup_jobs'::regclass AND contype='f'") == 0


@pytest.mark.asyncio
async def test_remove_first_keeps_sessions_snapshots_security_bindings_and_preference(removal):
    x = removal
    await x.c.execute('INSERT INTO public.personal_workspace_preferences(user_id,workspace_id) VALUES($1,$2)', x.user, x.initial)
    async with x.db.sessions() as session:
        before = dict(await user_snapshot(session, x.user))
    sessions = await x.c.fetch('SELECT * FROM public.auth_sessions ORDER BY id')
    cfg = verification_settings()
    assert await remove(x, x.initial) == x.second
    assert await x.c.fetchval('SELECT company_id FROM public.users WHERE id=$1', x.user) == x.other_agency
    assert await x.c.fetchval('SELECT workspace_id FROM public.personal_workspace_preferences WHERE user_id=$1', x.user) == x.second
    assert await x.c.fetch('SELECT * FROM public.auth_sessions ORDER BY id') == sessions
    security = await x.c.fetchrow('SELECT * FROM public.ws_account_security($1)', x.user)
    async with x.db.sessions() as session:
        current = dict(await user_snapshot(session, x.user))
    current.update(company_id=security['security_agency_id'], recovery_generation=security['recovery_generation'])
    assert binding(current, cfg, cfg.active_binding_key) == binding(before, cfg, cfg.active_binding_key)
    assert credential_binding(current, cfg, cfg.active_binding_key) == credential_binding(before, cfg, cfg.active_binding_key)
    assert (await x.client.get('/auth/me', headers=x.auth)).status_code == 200
    # Reapplication preserves the security identity and correction after a removal.
    snapshot = await x.c.fetchrow('SELECT * FROM public.workspace_account_security WHERE user_id=$1', x.user)
    await x.c.execute(MIGRATION.read_text())
    assert await x.c.fetchrow('SELECT * FROM public.workspace_account_security WHERE user_id=$1', x.user) == snapshot


@pytest.mark.asyncio
async def test_secondary_removal_preserves_reference_and_readdition_has_new_identity(removal):
    x = removal
    before = await x.c.fetchrow('SELECT company_id,password_recovery_generation FROM public.users WHERE id=$1', x.user)
    assert await remove(x, x.second) == x.initial
    assert await x.c.fetchrow('SELECT company_id,password_recovery_generation FROM public.users WHERE id=$1', x.user) == before
    added = await x.c.fetchval('INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2) RETURNING id',
                              x.user, x.other_agency)
    assert added != x.second
    assert await blockers(x, added) == []


@pytest.mark.asyncio
async def test_last_workspace_and_foreign_workspace_are_protected(removal):
    x = removal
    with pytest.raises(DBAPIError, match='Workspace not found'):
        await remove(x, x.foreign)
    await remove(x, x.second)
    assert await blockers(x, x.initial) == ['last_workspace']
    with pytest.raises(DBAPIError, match='Workspace removal blocked'):
        await remove(x, x.initial)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await x.c.execute('DELETE FROM public.personal_workspaces WHERE id=$1', x.initial)


@pytest.mark.parametrize('kind', [
    'buses_models', 'buses', 'depots', 'shifts', 'gtfs_trips', 'gtfs_stops',
    'prediction_runs', 'optimization_runs', 'yearly_analysis', 'yearly_analysis_weather_revisions',
])
@pytest.mark.asyncio
async def test_each_private_resource_family_blocks_removal(removal, kind):
    x = removal
    async with x.c.transaction():
        resource = await insert_resource(x.c, x, kind, x.initial)
    assert 'has_resources' in await blockers(x, x.initial)
    if kind in ('prediction_runs', 'optimization_runs'):
        assert 'pending_work' in await blockers(x, x.initial)
    with pytest.raises(DBAPIError, match='Workspace removal blocked'):
        await remove(x, x.initial)
    assert await x.c.fetchval(f'SELECT EXISTS(SELECT FROM public.{kind} WHERE id=$1)', resource)


@pytest.mark.parametrize('reason', ['owner_conflict', 'agency_conflict'])
@pytest.mark.asyncio
async def test_historical_link_and_legacy_bus_exception_prevent_mapping_loss(removal, reason):
    x = removal
    model = await x.c.fetchval("INSERT INTO public.buses_models(name,user_id) VALUES('Foreign',$1) RETURNING id", x.other_user)
    bus = await x.c.fetchval("INSERT INTO public.buses(name,user_id,bus_model_id) VALUES('Historical',$1,$2) RETURNING id", x.user, model)
    await x.c.execute("INSERT INTO public.workspace_resource_links(resource_kind,resource_id,workspace_id,owner_user_id,bus_id)"
                      " VALUES('bus',$1,$2,$3,$1)", bus, x.initial, x.user)
    assert 'has_resources' in await blockers(x, x.initial)
    await x.c.execute('DELETE FROM public.workspace_resource_links WHERE bus_id=$1', bus)
    await x.c.execute("INSERT INTO public.workspace_backfill_decisions(subject_kind,subject_id,policy_version,classification,disposition,workspace_id,reasons)"
                      " VALUES('account',$1,'initial-workspace-v1','resolved','initial_workspace',$2,'{}'),"
                      " ('bus',$3,'initial-workspace-v1','conflicting','preserved_unassigned',NULL,ARRAY[$4::text])",
                      x.user, x.initial, bus, reason)
    assert 'has_resources' in await blockers(x, x.initial)
    with pytest.raises(DBAPIError, match='Workspace removal blocked'):
        await remove(x, x.initial)


@pytest.mark.parametrize('status,blocked', [('pending', True), ('processing', True), ('succeeded', False), ('failed', False)])
@pytest.mark.asyncio
async def test_cleanup_outbox_blocks_only_pending_work_and_keeps_terminal_history(removal, status, blocked):
    x = removal
    async with x.c.transaction():
        job = await insert_cleanup(x.c, x, status)
    assert ('pending_work' in await blockers(x, x.initial)) == blocked
    if blocked:
        with pytest.raises(DBAPIError, match='Workspace removal blocked'):
            await remove(x, x.initial)
    else:
        await remove(x, x.initial)
        assert await x.c.fetchval('SELECT personal_workspace_id FROM public.elevation_profile_cleanup_jobs WHERE id=$1', job) == x.initial
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await x.c.execute("UPDATE public.elevation_profile_cleanup_jobs SET status='pending' WHERE id=$1", job)


@pytest.mark.asyncio
async def test_replacement_uses_surviving_preference_then_catalogue_order(removal):
    x = removal
    third_agency = await x.c.fetchval("INSERT INTO public.gtfs_agencies(gtfs_agency_id,agency_name,agency_url,agency_timezone)"
                                     " VALUES('third','A company','https://example.invalid','Europe/Zurich') RETURNING id")
    third = await x.c.fetchval('INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2) RETURNING id',
                               x.user, third_agency)
    await x.c.execute('INSERT INTO public.personal_workspace_preferences(user_id,workspace_id) VALUES($1,$2)', x.user, x.second)
    assert await remove(x, x.initial) == x.second
    assert await remove(x, x.second) == third
    assert await x.c.fetchval('SELECT company_id FROM public.users WHERE id=$1', x.user) == third_agency


@pytest.mark.asyncio
async def test_rollback_restores_reference_security_preference_and_workspace(removal):
    x = removal
    await x.c.execute('INSERT INTO public.personal_workspace_preferences(user_id,workspace_id) VALUES($1,$2)', x.user, x.initial)
    before = await x.c.fetchrow('SELECT * FROM public.workspace_account_security WHERE user_id=$1', x.user)
    transaction = x.c.transaction()
    await transaction.start()
    await x.c.fetchval('SELECT public.ws_remove_empty_workspace($1,$2)', x.user, x.initial)
    await transaction.rollback()
    assert await x.c.fetchrow('SELECT * FROM public.workspace_account_security WHERE user_id=$1', x.user) == before
    assert await x.c.fetchval('SELECT company_id FROM public.users WHERE id=$1', x.user) == x.agency
    assert await x.c.fetchval('SELECT workspace_id FROM public.personal_workspace_preferences WHERE user_id=$1', x.user) == x.initial
    assert await blockers(x, x.initial) == []


@pytest.mark.asyncio
async def test_explicit_credential_and_authority_changes_still_invalidate_security_identity(removal):
    x = removal
    await remove(x, x.initial)
    original = await x.c.fetchrow('SELECT * FROM public.ws_account_security($1)', x.user)
    await x.c.execute("UPDATE public.users SET password_hash='changed' WHERE id=$1", x.user)
    changed = await x.c.fetchrow('SELECT * FROM public.ws_account_security($1)', x.user)
    assert changed['recovery_generation'] == original['recovery_generation'] + 1
    await x.c.execute("UPDATE public.users SET role='admin' WHERE id=$1", x.user)
    assert (await x.c.fetchrow('SELECT * FROM public.ws_account_security($1)', x.user))['security_agency_id'] == x.other_agency


@pytest.mark.asyncio
async def test_populated_survivor_retains_bus_name_uniqueness(removal):
    x = removal
    async with x.c.transaction():
        await insert_resource(x.c, x, 'buses', x.second)
    await remove(x, x.initial)
    # The test helper chooses agency by workspace ID, independently of users.company_id.
    async with x.c.transaction():
        with pytest.raises(asyncpg.UniqueViolationError):
            await insert_resource(x.c, x, 'buses', x.second)


@pytest.mark.asyncio
async def test_concurrent_removals_keep_one_company(removal):
    x = removal
    async def attempt(workspace):
        try:
            return await remove(x, workspace)
        except Exception as error:
            return error
    outcomes = await asyncio.gather(attempt(x.initial), attempt(x.second))
    assert sum(isinstance(value, Exception) for value in outcomes) == 1
    assert 'Workspace removal blocked' in str(next(v for v in outcomes if isinstance(v, Exception)))
    assert await x.c.fetchval('SELECT count(*) FROM public.personal_workspaces WHERE owner_user_id=$1', x.user) == 1


@pytest.mark.parametrize('resource', ['bus', 'cleanup'])
@pytest.mark.asyncio
async def test_creation_before_removal_is_seen_after_waiting(removal, resource):
    x = removal
    writer = await connection()
    pending = None
    try:
        transaction = writer.transaction()
        await transaction.start()
        await set_context(writer, x, x.initial)
        if resource == 'bus':
            await writer.execute("INSERT INTO public.buses(name,user_id) VALUES('Concurrent',$1)", x.user)
        else:
            await insert_cleanup(writer, x)
        pending = asyncio.create_task(remove(x, x.initial))
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(pending), .1)
        await transaction.commit()
        with pytest.raises(DBAPIError, match='Workspace removal blocked'):
            await pending
    finally:
        await writer.close()
        if pending and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.parametrize('resource', ['bus', 'cleanup'])
@pytest.mark.asyncio
async def test_creation_after_removal_cannot_commit_orphan_resources(removal, resource):
    x = removal
    deleter, writer = await connection(), await connection()
    pending = None
    try:
        transaction = deleter.transaction()
        await transaction.start()
        await deleter.fetchval('SELECT public.ws_remove_empty_workspace($1,$2)', x.user, x.initial)
        async def create():
            async with writer.transaction():
                await set_context(writer, x, x.initial)
                if resource == 'bus':
                    await writer.execute("INSERT INTO public.buses(name,user_id) VALUES('Concurrent',$1)", x.user)
                else:
                    await writer.execute("INSERT INTO public.elevation_profile_cleanup_jobs(trip_id,payload) VALUES($1,'{}')", uuid4())
        pending = asyncio.create_task(create())
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(pending), .1)
        await transaction.commit()
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await pending
    finally:
        await deleter.close()
        await writer.close()
        if pending and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_removed_preference_uses_first_surviving_company(removal):
    x = removal
    agency = await x.c.fetchval("INSERT INTO public.gtfs_agencies(gtfs_agency_id,agency_name,agency_url,agency_timezone)"
                                " VALUES('alphabetical','A company','https://example.invalid','Europe/Zurich') RETURNING id")
    workspace = await x.c.fetchval("INSERT INTO public.personal_workspaces(owner_user_id,agency_id)"
                                   " VALUES($1,$2) RETURNING id", x.user, agency)
    await x.c.execute("INSERT INTO public.personal_workspace_preferences(user_id,workspace_id)"
                      " VALUES($1,$2)", x.user, x.initial)
    assert await remove(x, x.initial) == workspace
    assert await x.c.fetchval("SELECT workspace_id FROM public.personal_workspace_preferences WHERE user_id=$1",
                              x.user) == workspace


@pytest.mark.asyncio
async def test_account_and_first_workspace_can_be_created_atomically(removal):
    x = removal
    owner = uuid4()
    async with x.c.transaction():
        await x.c.execute("INSERT INTO public.users(id,company_id,email,full_name,password_hash,role)"
                          " VALUES($1,$2,$3,'Example','synthetic','analyst')", owner, x.agency, str(owner)+'@example.invalid')
        await x.c.execute("INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2)",
                          owner, x.agency)
    assert await x.c.fetchval("SELECT security_agency_id FROM public.workspace_account_security WHERE user_id=$1",
                              owner) == x.agency
    await x.c.execute("DELETE FROM public.users WHERE id=$1", owner)
    assert not await x.c.fetchval("SELECT EXISTS(SELECT FROM public.personal_workspaces WHERE owner_user_id=$1)", owner)


@pytest.mark.asyncio
async def test_migration_rejects_incomplete_historical_cutover(active):
    x = active
    await x.c.execute((ROOT / 'db/migrations/023_workspace_account_transition.sql').read_text())
    await x.c.execute((ROOT / 'db/migrations/025_workspace_elevation_outbox.sql').read_text())
    with pytest.raises(asyncpg.RaiseError, match='completed account/history transition'):
        await x.c.execute(MIGRATION.read_text())
    await x.c.execute('ROLLBACK')
    assert await x.c.fetchval("SELECT to_regclass('public.workspace_account_security')") is None


@pytest.mark.asyncio
async def test_migration_rejects_a_cleanup_queue_with_foreign_keys(active):
    x = active
    await x.c.execute((ROOT / 'db/migrations/023_workspace_account_transition.sql').read_text())
    await x.c.execute((ROOT / 'db/migrations/024_workspace_historical_access.sql').read_text())
    with pytest.raises(asyncpg.RaiseError, match='migration 025'):
        await x.c.execute(MIGRATION.read_text())
    await x.c.execute('ROLLBACK')
    assert await x.c.fetchval("SELECT to_regclass('public.workspace_account_security')") is None
