"""Destructive SQL regressions, restricted to an explicitly disposable database."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.supervision_schema import validate_supervision_schema
from app.models import AuditEvents, AuthSessions, SupervisionState, Shifts


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / 'db/migrations/013_supervision_schema.sql'
OPERATION_MIGRATION = ROOT / 'db/migrations/014_simulation_audit_operation.sql'
HISTORY_MIGRATION = ROOT / 'db/migrations/015_supervision_history_floors.sql'
GLOBAL_MIGRATION = ROOT / 'db/migrations/016_global_supervisor_storage.sql'
RECOVERY_MIGRATION = ROOT / 'db/migrations/017_password_recovery.sql'
INIT = ROOT / 'db/elettra_schema_init.sql'
MARKER = '-- Incremental schema foundation: 013_supervision_schema.sql\n'
RUNTIME = 'elettra_supervision_test_runtime'
MAINTENANCE = 'elettra_supervision_test_maintenance'


def disposable_dsn(url):
    parsed = urlparse(url)
    if (parsed.scheme not in {'postgresql', 'postgresql+asyncpg'}
        or parsed.hostname not in {'127.0.0.1', 'localhost'}
        or parsed.path != '/elettra_supervision_tests' or parsed.query or parsed.fragment):
        raise ValueError('Supervision SQL tests accept only loopback database elettra_supervision_tests')
    return url.replace('postgresql+asyncpg://', 'postgresql://', 1)


@pytest_asyncio.fixture
async def database():
    url = os.getenv('SUPERVISION_TEST_DATABASE_URL')
    if not url:
        if os.getenv('GITHUB_ACTIONS') == 'true':
            pytest.fail('SUPERVISION_TEST_DATABASE_URL is mandatory in CI')
        pytest.skip('Run scripts/test_supervision_schema.sh for disposable SQL tests')
    dsn = disposable_dsn(url)
    connection = await asyncpg.connect(dsn)
    engine = None
    admin_engine = None
    try:
        assert await connection.fetchval('SELECT current_database()') == 'elettra_supervision_tests'
        await connection.execute('DROP SCHEMA public CASCADE; CREATE SCHEMA public')
        await connection.execute(INIT.read_text().split(MARKER)[0])
        await connection.execute(MIGRATION.read_text())
        await connection.execute(OPERATION_MIGRATION.read_text())
        await connection.execute(HISTORY_MIGRATION.read_text())
        await connection.execute(GLOBAL_MIGRATION.read_text())
        for role, group in ((RUNTIME, 'elettra_audit_writer'), (MAINTENANCE, 'elettra_audit_maintainer')):
            await connection.execute(f'DROP ROLE IF EXISTS {role}; CREATE ROLE {role} NOLOGIN; GRANT {group} TO {role}')
        await connection.execute(f"ALTER ROLE {RUNTIME} LOGIN PASSWORD 'local-only-supervision-tests'")
        admin_url = make_url(dsn).set(drivername='postgresql+asyncpg')
        engine = create_async_engine(
            admin_url.set(username=RUNTIME, password='local-only-supervision-tests'), poolclass=NullPool,
        )
        admin_engine = create_async_engine(admin_url, poolclass=NullPool)
        yield SimpleNamespace(connection=connection, sessions=async_sessionmaker(engine, expire_on_commit=False),
                              admin_sessions=async_sessionmaker(admin_engine, expire_on_commit=False))
    finally:
        if engine:
            await engine.dispose()
        if admin_engine:
            await admin_engine.dispose()
        await connection.close()


async def preflight(database):
    async with database.sessions() as session:
        await validate_supervision_schema(session)


async def seed_owner(connection):
    agency, user = uuid4(), uuid4()
    await connection.execute(
        "INSERT INTO public.gtfs_agencies(id,gtfs_agency_id,agency_name,agency_url,agency_timezone) "
        "VALUES($1,$2,'Original agency','https://example.invalid','Europe/Zurich')", agency, str(agency),
    )
    await connection.execute(
        "INSERT INTO public.users(id,company_id,email,full_name,password_hash,role) VALUES($1,$2,$3,'Test owner','not-a-password','analyst')",
        user, agency, f'{user}@example.invalid',
    )
    return agency, user


async def event(connection, **overrides):
    values = dict(category='activity', action='work.created', outcome='succeeded', actor_kind='system', deduplication_key=str(uuid4()))
    values.update(overrides)
    columns = ','.join(values)
    params = ','.join(f'${i}' for i in range(1, len(values) + 1))
    return await connection.fetchval(f'INSERT INTO public.audit_events ({columns}) VALUES ({params}) RETURNING id', *values.values())


@pytest.mark.parametrize('url', [
    'postgresql://test@127.0.0.1:9004/elettra',
    'postgresql://test@remote.example/elettra_supervision_tests',
    'postgresql://test@127.0.0.1/elettra_supervision_tests?host=remote',
    'postgresql://test@127.0.0.1/elettra_supervision_tests#fragment',
    'postgresql://test@127.0.0.1/elettra_supervision_tests_backup',
])
def test_sql_target_guard_rejects_deployment_and_ambiguous_targets(url):
    with pytest.raises(ValueError, match='only loopback'):
        disposable_dsn(url)


@pytest.mark.asyncio
async def test_migration_models_and_restricted_runtime_preflight_agree(database):
    await preflight(database)
    async with database.sessions() as session:
        state = await session.get(SupervisionState, True)
        assert state.schema_version == 1
        assert state.activated_at is None
        assert list(await session.scalars(select(AuditEvents))) == []
        assert list(await session.scalars(select(AuthSessions))) == []
    # Business-table grants are separate from the audit-writer group.
    async with database.admin_sessions() as session:
        # Schema regeneration must preserve migration-011 planner columns too.
        await session.execute(select(Shifts).limit(0))


@pytest.mark.asyncio
async def test_reapplication_preserves_activation_events_sessions_and_users(database):
    c = database.connection
    agency, user = await seed_owner(c)
    await c.execute('UPDATE public.supervision_state SET activated_at=clock_timestamp()')
    await c.execute("UPDATE public.supervision_state SET activity_history_from=clock_timestamp()-interval '1 day'")
    state = await c.fetchrow('SELECT * FROM public.supervision_state')
    event_id = await event(c, owner_user_id=user, resource_agency_id=agency, resource_agency_name='Original agency')
    sid = await c.fetchval("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,expires_at) "
                           "VALUES($1,$2,'Original agency',clock_timestamp()+interval '1 hour') RETURNING id", user, agency)
    await c.execute(MIGRATION.read_text())
    await c.execute(OPERATION_MIGRATION.read_text())
    await c.execute(HISTORY_MIGRATION.read_text())
    await c.execute(GLOBAL_MIGRATION.read_text())
    assert await c.fetchrow('SELECT * FROM public.supervision_state') == state
    assert await c.fetchval('SELECT id FROM public.audit_events') == event_id
    assert await c.fetchval('SELECT id FROM public.auth_sessions') == sid
    assert await c.fetchval('SELECT role FROM public.users WHERE id=$1', user) == 'analyst'
    await preflight(database)


async def schema_snapshot(c):
    return await c.fetch("""
        SELECT table_name,column_name,data_type,udt_name,is_nullable,column_default,character_maximum_length
        FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position
    """), await c.fetch("""
        SELECT cl.relname,c.conname,pg_get_constraintdef(c.oid) AS definition FROM pg_constraint c
        JOIN pg_class cl ON cl.oid=c.conrelid JOIN pg_namespace n ON n.oid=cl.relnamespace
        WHERE n.nspname='public' ORDER BY cl.relname,c.conname
    """), await c.fetch("SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY tablename,indexname")


@pytest.mark.asyncio
async def test_fresh_init_and_incremental_migration_have_matching_schema(database):
    c = database.connection
    await c.execute(RECOVERY_MIGRATION.read_text())
    await c.execute((ROOT/'db/migrations/018_email_verification.sql').read_text())
    await c.execute((ROOT/'db/migrations/019_personal_workspaces.sql').read_text())
    await c.execute((ROOT/'db/migrations/020_workspace_backfill_decisions.sql').read_text())
    await c.execute((ROOT/'db/migrations/021_workspace_operations.sql').read_text())
    await c.execute((ROOT/'db/migrations/022_workspace_simulations.sql').read_text())
    await c.execute((ROOT/'db/migrations/023_workspace_account_transition.sql').read_text())
    await c.execute((ROOT/'db/migrations/024_workspace_historical_access.sql').read_text())
    await c.execute((ROOT/'db/migrations/025_workspace_elevation_outbox.sql').read_text())
    route_index = (ROOT / 'db/migrations/026_gtfs_trips_route_index.sql').read_text()
    await c.execute(route_index)
    await c.execute(route_index)
    assert await c.fetchval("SELECT pg_get_indexdef('public.gtfs_trips_route_id_idx'::regclass, 1, true)") == 'route_id'
    await c.execute((ROOT / 'db/migrations/027_workspace_removal.sql').read_text())
    await c.execute((ROOT / 'db/migrations/028_workspace_removal_api.sql').read_text())
    incremental = await schema_snapshot(c)
    await c.execute('DROP SCHEMA public CASCADE; CREATE SCHEMA public')
    await c.execute(INIT.read_text())
    assert await schema_snapshot(c) == incremental
    await preflight(database)


@pytest.mark.asyncio
async def test_upgrade_preserves_preexisting_work_without_inventing_history(database):
    c = database.connection
    await c.execute('DROP SCHEMA public CASCADE; CREATE SCHEMA public')
    await c.execute(INIT.read_text().split(MARKER)[0])
    agency, user = await seed_owner(c)
    run = await c.fetchrow("INSERT INTO public.optimization_runs(user_id,mode,input_params) VALUES($1,'battery_only','{}') RETURNING *", user)
    analysis = await c.fetchrow("INSERT INTO public.yearly_analysis(name,features) VALUES('Legacy analysis','{\"custom\":true}') RETURNING *")
    await c.execute(MIGRATION.read_text())
    await c.execute(OPERATION_MIGRATION.read_text())
    await c.execute(HISTORY_MIGRATION.read_text())
    await c.execute(GLOBAL_MIGRATION.read_text())
    for table, old in (('optimization_runs', run), ('yearly_analysis', analysis)):
        current = await c.fetchrow(f'SELECT * FROM public.{table} WHERE id=$1', old['id'])
        assert all(current[key] == value for key, value in old.items())
        assert current['agency_id_at_creation'] is current['agency_name_at_creation'] is None
    assert await c.fetchval('SELECT role FROM public.users WHERE id=$1', user) == 'analyst'
    assert await c.fetchval('SELECT count(*) FROM public.audit_events') == 0
    assert await c.fetchval('SELECT count(*) FROM public.auth_sessions') == 0
    assert await c.fetchval('SELECT activated_at FROM public.supervision_state') is None
    await preflight(database)


def test_canonical_dump_regeneration_preserves_migration_blocks(tmp_path):
    source = (ROOT / 'db/elettra_schema.sql').read_text()
    init = INIT.read_text()
    for name in ('012_auth_attempt_counters.sql', '013_supervision_schema.sql', '014_simulation_audit_operation.sql', '015_supervision_history_floors.sql', '016_global_supervisor_storage.sql', '017_password_recovery.sql', '018_email_verification.sql', '019_personal_workspaces.sql', '020_workspace_backfill_decisions.sql', '021_workspace_operations.sql', '022_workspace_simulations.sql', '023_workspace_account_transition.sql', '024_workspace_historical_access.sql', '025_workspace_elevation_outbox.sql',
                 '026_gtfs_trips_route_index.sql', '027_workspace_removal.sql', '028_workspace_removal_api.sql'):
        sql = (ROOT / 'db/migrations' / name).read_text()
        assert sql in source
        assert sql in init
    (tmp_path / 'db').mkdir()
    (tmp_path / 'db/elettra_schema.sql').write_text(source)
    subprocess.run(['bash', str(ROOT / 'scripts/prepare_init_schema.sh')], cwd=tmp_path,
                   check=True, capture_output=True, text=True)
    assert (tmp_path / 'db/elettra_schema_init.sql').read_text() == init


@pytest.mark.asyncio
async def test_audit_history_and_session_snapshots_survive_resource_and_account_deletion(database):
    c = database.connection
    agency, user = await seed_owner(c)
    resource = await c.fetchval("INSERT INTO public.yearly_analysis(name,agency_id_at_creation,agency_name_at_creation) "
                               "VALUES('Saved work',$1,'Original agency') RETURNING id", agency)
    sid = await c.fetchval("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,expires_at) "
                           "VALUES($1,$2,'Original agency',clock_timestamp()+interval '1 hour') RETURNING id", user, agency)
    eid = await event(c, actor_kind='user', actor_user_id=user, actor_role='analyst', actor_agency_id=agency,
                      actor_agency_name='Original agency', owner_user_id=user, resource_agency_id=agency,
                      resource_agency_name='Original agency', resource_id=resource, session_id=sid)
    await c.execute('DELETE FROM public.yearly_analysis WHERE id=$1', resource)
    await c.execute('DELETE FROM public.gtfs_agencies WHERE id=$1', agency)
    row = await c.fetchrow('SELECT * FROM public.audit_events WHERE id=$1', eid)
    assert row['actor_user_id'] == row['owner_user_id'] == user
    assert row['resource_id'] == resource
    assert row['resource_agency_name'] == 'Original agency'
    assert await c.fetchval('SELECT user_id FROM public.auth_sessions WHERE id=$1', sid) == user
    await c.execute('DELETE FROM public.auth_sessions WHERE id=$1', sid)
    assert await c.fetchval('SELECT session_id FROM public.audit_events WHERE id=$1', eid) == sid


@pytest.mark.asyncio
async def test_writer_can_append_but_not_rewrite_delete_or_truncate_history(database):
    c = database.connection
    await c.execute(f'SET ROLE {RUNTIME}')
    try:
        eid = await event(c)
        assert await c.fetchval('SELECT count(*) FROM public.audit_events') == 1
        for sql in ("UPDATE public.audit_events SET outcome='failed'", 'DELETE FROM public.audit_events', 'TRUNCATE public.audit_events'):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.execute(sql)
    finally:
        await c.execute('RESET ROLE')
    # A mistaken future UPDATE grant is still blocked by the immutable trigger.
    await c.execute(f'GRANT UPDATE ON public.audit_events TO {RUNTIME}; SET ROLE {RUNTIME}')
    try:
        with pytest.raises(asyncpg.CheckViolationError, match='immutable'):
            await c.execute("UPDATE public.audit_events SET outcome='failed' WHERE id=$1", eid)
    finally:
        await c.execute('RESET ROLE')
    with pytest.raises(RuntimeError, match='audit_mutate'):
        await preflight(database)


@pytest.mark.asyncio
async def test_maintenance_can_purge_events_but_never_update_them(database):
    c = database.connection
    await event(c)
    await c.execute(f'SET ROLE {MAINTENANCE}')
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await c.execute("UPDATE public.audit_events SET outcome='failed'")
        assert await c.execute('DELETE FROM public.audit_events') == 'DELETE 1'
    finally:
        await c.execute('RESET ROLE')


@pytest.mark.asyncio
@pytest.mark.parametrize('grant, expected', [
    (f'GRANT DELETE ON public.audit_events TO {RUNTIME}', 'audit_mutate'),
    (f'GRANT UPDATE(metadata) ON public.audit_events TO {RUNTIME}', 'audit_column_update'),
    (f'GRANT elettra_audit_maintainer TO {RUNTIME}', 'maintenance_member'),
    (f'GRANT UPDATE ON public.auth_sessions TO {RUNTIME}', 'session update'),
    (f'GRANT UPDATE(activated_at) ON public.supervision_state TO {RUNTIME}', 'state_column_update'),
    (f'ALTER SCHEMA public OWNER TO {RUNTIME}', 'schema_owner'),
    (f'ALTER FUNCTION public.guard_auth_session_update() OWNER TO {RUNTIME}', 'auth_sessions_guard'),
])
async def test_preflight_rejects_effective_privilege_escalation(database, grant, expected):
    await database.connection.execute(grant)
    with pytest.raises(RuntimeError, match=expected):
        await preflight(database)


@pytest.mark.asyncio
async def test_preflight_refuses_owner_superuser_connection(database):
    # The test fixture uses superuser only to install/reset its disposable schema.
    async with database.admin_sessions() as session:
        with pytest.raises(RuntimeError, match='unsafe_identity'):
            await validate_supervision_schema(session)


@pytest.mark.asyncio
async def test_set_role_does_not_hide_privileged_connection_identity(database):
    async with database.admin_sessions() as session:
        await session.execute(text(f'SET ROLE {RUNTIME}'))
        with pytest.raises(RuntimeError, match='unsafe_identity'):
            await validate_supervision_schema(session)


@pytest.mark.asyncio
@pytest.mark.parametrize('damage, expected', [
    ('DROP TABLE public.audit_events', 'audit_events'),
    ('DROP INDEX public.audit_events_owner_idx', 'audit_events_owner_idx'),
    ('ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_metadata_check', 'audit_events_metadata_check'),
    ('ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_metadata_check; ALTER TABLE public.audit_events ADD CONSTRAINT audit_events_metadata_check CHECK (true)', 'constraint definition'),
    ('ALTER TABLE public.auth_sessions DISABLE TRIGGER auth_sessions_guard', 'auth_sessions_guard'),
    ('CREATE OR REPLACE FUNCTION public.reject_audit_event_update() RETURNS trigger LANGUAGE plpgsql AS $$BEGIN RETURN NEW; END;$$', 'audit_events_immutable'),
    ('ALTER TABLE public.users DROP CONSTRAINT users_role_check', 'users_role_check'),
    ('DELETE FROM public.supervision_state', 'singleton'),
    ('ALTER TABLE public.optimization_runs ALTER COLUMN agency_name_at_creation TYPE text', 'agency_name_at_creation'),
    ('DROP INDEX public.prediction_runs_audit_operation_idx', 'prediction_runs_audit_operation_idx'),
    ('ALTER TABLE public.optimization_runs DROP COLUMN audit_operation_id', 'audit_operation_id'),
    ('ALTER TABLE public.optimization_runs DISABLE TRIGGER optimization_runs_audit_operation_guard', 'optimization_runs_audit_operation_guard'),
])
async def test_preflight_rejects_missing_partial_or_weakened_schema(database, damage, expected):
    await database.connection.execute(damage)
    with pytest.raises(RuntimeError, match=expected):
        await preflight(database)


@pytest.mark.asyncio
@pytest.mark.parametrize('values', [
    {'metadata': '[]'}, {'metadata': json.dumps({'x': 'z' * 8192})},
    {'actor_kind': 'user'}, {'actor_kind': 'anonymous', 'actor_user_id': uuid4()},
    {'actor_kind': 'system', 'actor_role': 'supervisor'},
    {'subject_hash': 'plaintext-email@example.invalid', 'hash_key_version': '1'},
    {'subject_hash': 'a' * 64}, {'hash_key_version': '1'},
    {'category': 'security'}, {'action': 'unknown.action'}, {'outcome': 'unknown'},
    {'schema_version': 2}, {'deduplication_key': '   '},
    {'resource_agency_id': uuid4()},
])
async def test_audit_storage_rejects_invalid_or_oversized_events(database, values):
    with pytest.raises(asyncpg.CheckViolationError):
        await event(database.connection, **values)


@pytest.mark.asyncio
async def test_deduplication_is_enforced_and_metadata_maps_without_reserved_attribute(database):
    c = database.connection
    eid = await event(c, metadata='{"changed_fields":["name"]}', deduplication_key='operation:resource:created')
    with pytest.raises(asyncpg.UniqueViolationError):
        await event(c, deduplication_key='operation:resource:created')
    async with database.sessions() as session:
        row = await session.get(AuditEvents, eid)
        assert row.event_metadata == {'changed_fields': ['name']}


@pytest.mark.asyncio
async def test_session_identity_expiry_presence_and_revocation_guards(database):
    c = database.connection
    now = datetime.now(timezone.utc) - timedelta(seconds=10)
    sid = await c.fetchval("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,created_at,last_seen_at,expires_at) "
                           "VALUES($1,$2,'Agency',$3,$3,$4) RETURNING id", uuid4(), uuid4(), now, now + timedelta(hours=1))
    await c.execute(f'SET ROLE {RUNTIME}')
    try:
        await c.execute('UPDATE public.auth_sessions SET last_seen_at=$1 WHERE id=$2', now + timedelta(seconds=1), sid)
        await c.execute("UPDATE public.auth_sessions SET ended_at=clock_timestamp(),end_reason='logout' WHERE id=$1", sid)
        with pytest.raises(asyncpg.CheckViolationError):
            await c.execute('UPDATE public.auth_sessions SET ended_at=NULL,end_reason=NULL WHERE id=$1', sid)
        with pytest.raises(asyncpg.CheckViolationError):
            await c.execute('UPDATE public.auth_sessions SET last_seen_at=$1 WHERE id=$2', now, sid)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await c.execute("UPDATE public.auth_sessions SET expires_at=expires_at+interval '1 hour' WHERE id=$1", sid)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await c.execute('DELETE FROM public.auth_sessions WHERE id=$1', sid)
    finally:
        await c.execute('RESET ROLE')
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute('UPDATE public.auth_sessions SET user_id=$1 WHERE id=$2', uuid4(), sid)


@pytest.mark.asyncio
@pytest.mark.parametrize('invalid', ['expiry', 'seen_before_login', 'seen_after_expiry', 'half_revocation', 'invalid_reason', 'early_revocation', 'blank_agency'])
async def test_session_storage_rejects_invalid_time_and_revocation_pairs(database, invalid):
    now = datetime.now(timezone.utc)
    values = dict(user_id=uuid4(), agency_id_at_login=uuid4(), agency_name_at_login='Agency',
                  created_at=now, last_seen_at=now, expires_at=now + timedelta(hours=1))
    if invalid == 'expiry':
        values['expires_at'] = now
    elif invalid == 'seen_before_login':
        values['last_seen_at'] = now - timedelta(seconds=1)
    elif invalid == 'seen_after_expiry':
        values['last_seen_at'] = now + timedelta(hours=2)
    elif invalid == 'half_revocation':
        values['end_reason'] = 'logout'
    elif invalid == 'invalid_reason':
        values.update(ended_at=now, end_reason='unexpected')
    elif invalid == 'early_revocation':
        values.update(ended_at=now - timedelta(seconds=1), end_reason='logout')
    else:
        values['agency_name_at_login'] = '   '
    with pytest.raises(asyncpg.CheckViolationError):
        await database.connection.execute(
            f"INSERT INTO public.auth_sessions ({','.join(values)}) VALUES ({','.join(f'${i}' for i in range(1,len(values)+1))})", *values.values(),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize('table', ['prediction_runs', 'optimization_runs', 'yearly_analysis'])
async def test_work_context_cannot_be_relabelled_or_backfilled(database, table):
    c = database.connection
    agency, user = await seed_owner(c)
    if table == 'yearly_analysis':
        values = {'name': 'Analysis'}
    elif table == 'optimization_runs':
        values = {'user_id': user, 'mode': 'battery_only', 'input_params': '{}'}
    else:
        model = await c.fetchval("INSERT INTO public.buses_models(name,user_id) VALUES('Model',$1) RETURNING id", user)
        bus = await c.fetchval("INSERT INTO public.buses(name,user_id,bus_model_id) VALUES('Bus',$1,$2) RETURNING id", user, model)
        shift = await c.fetchval("INSERT INTO public.shifts(name,bus_id) VALUES('Block',$1) RETURNING id", bus)
        values = dict(user_id=user, shift_id=shift, bus_model_id=model, model_name='Model', external_temp_celsius=10)
    async def insert(context):
        data = {**values, **context}
        return await c.fetchval(f"INSERT INTO public.{table} ({','.join(data)}) VALUES ({','.join(f'${i}' for i in range(1,len(data)+1))}) RETURNING id", *data.values())
    legacy = await insert({})
    recorded = await insert({'agency_id_at_creation': agency, 'agency_name_at_creation': 'Original agency'})
    await c.execute("UPDATE public.gtfs_agencies SET agency_name='Renamed' WHERE id=$1", agency)
    for target in (legacy, recorded):
        with pytest.raises(asyncpg.CheckViolationError):
            await c.execute(f'UPDATE public.{table} SET agency_id_at_creation=$1,agency_name_at_creation=$2 WHERE id=$3', uuid4(), 'Other agency', target)
    assert await c.fetchval(f'SELECT agency_id_at_creation FROM public.{table} WHERE id=$1', legacy) is None
    assert await c.fetchval(f'SELECT agency_name_at_creation FROM public.{table} WHERE id=$1', recorded) == 'Original agency'
    await c.execute(f'UPDATE public.{table} SET agency_name_at_creation=agency_name_at_creation WHERE id=$1', recorded)


@pytest.mark.asyncio
async def test_activation_is_one_way_and_writer_cannot_enable_it(database):
    c = database.connection
    await c.execute(f'SET ROLE {RUNTIME}')
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await c.execute('UPDATE public.supervision_state SET activated_at=clock_timestamp()')
    finally:
        await c.execute('RESET ROLE')
    await c.execute(f'SET ROLE {MAINTENANCE}')
    try:
        await c.execute('UPDATE public.supervision_state SET activated_at=clock_timestamp()')
        with pytest.raises(asyncpg.CheckViolationError):
            await c.execute('UPDATE public.supervision_state SET activated_at=NULL')
    finally:
        await c.execute('RESET ROLE')


@pytest.mark.asyncio
async def test_db_role_change_does_not_open_http_supervisor_assignment(database):
    from app.schemas.auth import RoleEnum
    from app.schemas.database import UsersCreate, UsersUpdate
    from pydantic import ValidationError

    assert {r.value for r in RoleEnum} == {'admin', 'analyst', 'viewer'}
    with pytest.raises(ValidationError):
        UsersCreate(company_id=uuid4(), email='test@example.com', full_name='Test', password='Elettra-Unique_8Qz4!', role='supervisor')
    with pytest.raises(ValidationError):
        UsersUpdate(role='supervisor')
    agency, user = await seed_owner(database.connection)
    await database.connection.execute("UPDATE public.users SET role='supervisor' WHERE id=$1", user)
    assert await database.connection.fetchval('SELECT company_id FROM public.users WHERE id=$1', user) == agency
