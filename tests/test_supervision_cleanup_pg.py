"""Retention deletes on an explicitly disposable DB with real restricted grants."""
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.exc import DBAPIError

from app.core.supervision_config import SupervisionSettings
from app.services.supervision_cleanup import CleanupError, CleanupOptions, LOCK_KEYS, cleanup_batch, cleanup_supervision
from test_supervision_schema_pg import database, seed_owner, event, RUNTIME, MAINTENANCE  # noqa: F401


@pytest_asyncio.fixture
async def maintenance(database):
    c = database.connection
    agency, owner = await seed_owner(c)
    await c.execute(f"ALTER ROLE {MAINTENANCE} LOGIN PASSWORD 'local-only-maintenance-tests'")
    url = make_url(str(database.admin_sessions.kw['bind'].url)).set(
        username=MAINTENANCE, password='local-only-maintenance-tests')
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        yield SimpleNamespace(db=database, c=c, agency=agency, owner=owner,
                              sessions=async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()


async def session_row(x, now, *, expires, ended=None):
    rid = uuid4()
    created = now-timedelta(days=800)
    await x.c.execute("INSERT INTO public.auth_sessions(id,user_id,agency_id_at_login,agency_name_at_login,created_at,expires_at,last_seen_at,ended_at,end_reason) "
                      "VALUES($1,$2,$3,'Test agency',$4,$5,$4,$6,$7)", rid, x.owner, x.agency, created, expires, ended, 'logout' if ended else None)
    return rid


@pytest.mark.asyncio
async def test_cutoffs_keep_boundaries_active_sessions_business_and_retained_history(maintenance):
    x = maintenance
    state_before = await x.c.fetchrow('SELECT id,schema_version,installed_at,activated_at FROM public.supervision_state')
    async with x.sessions() as db:
        async with db.begin():
            now = (await db.execute(text('SELECT transaction_timestamp()'))).scalar_one()
            gone_activity = await event(x.c, occurred_at=now-timedelta(days=181))
            kept_activity = await event(x.c, occurred_at=now-timedelta(days=180))
            gone_security = await event(x.c, category='security', action='auth.login_failed', occurred_at=now-timedelta(days=31))
            kept_security = await event(x.c, category='security', action='auth.login_failed', occurred_at=now-timedelta(days=30))
            active = await session_row(x, now, expires=now+timedelta(days=1))
            old_expiry = await session_row(x, now, expires=now-timedelta(days=31))
            old_end = await session_row(x, now, expires=now+timedelta(days=1), ended=now-timedelta(days=31))
            earlier_expiry = await session_row(x, now, expires=now-timedelta(days=31), ended=now-timedelta(days=1))
            earlier_end = await session_row(x, now, expires=now-timedelta(days=1), ended=now-timedelta(days=31))
            boundary = await session_row(x, now, expires=now-timedelta(days=30))
            recent_expiry = await session_row(x, now, expires=now-timedelta(days=29))
            recent_end = await session_row(x, now, expires=now+timedelta(days=1), ended=now-timedelta(days=29))
            history = await event(x.c, actor_kind='user', actor_user_id=x.owner, actor_role='analyst',
                                  session_id=old_expiry, occurred_at=now-timedelta(days=5))
            result = await cleanup_batch(db, SupervisionSettings(), CleanupOptions(apply=True))
            assert result['counts'] == dict(activity=1, security=1, sessions=4)
    assert await x.c.fetchval('SELECT count(*) FROM public.users WHERE id=$1', x.owner) == 1
    assert await x.c.fetchval('SELECT count(*) FROM public.gtfs_agencies WHERE id=$1', x.agency) == 1
    assert await x.c.fetchrow('SELECT id,schema_version,installed_at,activated_at FROM public.supervision_state') == state_before
    floors = await x.c.fetchrow('SELECT activity_history_from,security_history_from,sessions_history_from FROM public.supervision_state')
    assert floors['activity_history_from'] == now-timedelta(days=180)
    assert floors['security_history_from'] == floors['sessions_history_from'] == now-timedelta(days=30)
    assert set(await x.c.fetchval('SELECT array_agg(id) FROM public.auth_sessions')) == {active, boundary, recent_expiry, recent_end}
    ids = set(await x.c.fetchval('SELECT array_agg(id) FROM public.audit_events'))
    assert {kept_activity, kept_security, history} == ids
    assert not {gone_activity, gone_security} & ids
    assert await x.c.fetchval('SELECT session_id FROM public.audit_events WHERE id=$1', history) == old_expiry


@pytest.mark.asyncio
async def test_preview_is_bounded_read_only_and_apply_repeats_until_backlog_drains(maintenance):
    x = maintenance
    now = await x.c.fetchval('SELECT clock_timestamp()')
    for _ in range(5):
        await event(x.c, occurred_at=now-timedelta(days=200))
        await event(x.c, category='security', action='auth.login_failed', occurred_at=now-timedelta(days=40))
    await session_row(x, now, expires=now-timedelta(days=40))
    preview = await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(batch_size=2, max_batches=10))
    assert preview['apply'] is False and preview['batches'] == 1 and preview['more_possible']
    assert preview['counts'] == dict(activity=2, security=2, sessions=1)
    assert await x.c.fetchval('SELECT count(*) FROM public.audit_events') == 10
    limited = await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True, batch_size=2, max_batches=1))
    assert limited['counts'] == dict(activity=2, security=2, sessions=1) and limited['more_possible']
    assert await x.c.fetchval('SELECT count(*) FROM public.audit_events') == 6
    drained = await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True, batch_size=2))
    assert drained['counts'] == dict(activity=3, security=3, sessions=0) and not drained['more_possible']
    again = await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True))
    assert again['counts'] == dict(activity=0, security=0, sessions=0)


@pytest.mark.asyncio
async def test_shared_custom_retention_policy_is_used_without_mutating_installation(maintenance):
    x = maintenance
    now = await x.c.fetchval('SELECT clock_timestamp()')
    for days in (.5, 1.5): await event(x.c, occurred_at=now-timedelta(days=days))
    for days in (1.5, 2.5): await event(x.c, category='security', action='auth.login_failed', occurred_at=now-timedelta(days=days))
    for days in (2.5, 3.5): await session_row(x, now, expires=now-timedelta(days=days))
    policy = SupervisionSettings(activity_retention_days=1, security_retention_days=2, ended_session_retention_days=3)
    result = await cleanup_supervision(x.sessions, policy, CleanupOptions(apply=True))
    assert result['policy'] == policy.model_dump()
    assert result['counts'] == dict(activity=1, security=1, sessions=1)


@pytest.mark.asyncio
async def test_competing_maintenance_yields_without_false_completion(maintenance):
    x = maintenance
    await event(x.c, occurred_at=(await x.c.fetchval('SELECT clock_timestamp()'))-timedelta(days=200))
    await x.c.execute('BEGIN')
    try:
        await x.c.execute('SELECT pg_advisory_xact_lock($1,$2)', *LOCK_KEYS)
        busy = await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True))
        assert busy['busy'] and busy['more_possible'] and busy['batches'] == 0
        assert busy['counts'] == dict(activity=0, security=0, sessions=0)
        assert await x.c.fetchval('SELECT count(*) FROM public.audit_events') == 1
    finally:
        await x.c.execute('ROLLBACK')
    assert (await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True)))['counts']['activity'] == 1


@pytest.mark.asyncio
async def test_later_delete_failure_rolls_back_the_entire_batch(maintenance):
    x = maintenance
    now = await x.c.fetchval('SELECT clock_timestamp()')
    await event(x.c, occurred_at=now-timedelta(days=200))
    await session_row(x, now, expires=now-timedelta(days=40))
    await x.c.execute("CREATE FUNCTION public.reject_test_cleanup() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'cleanup failure' USING ERRCODE='23514'; END; $$; "
                      "CREATE TRIGGER reject_test_cleanup BEFORE DELETE ON public.auth_sessions FOR EACH ROW EXECUTE FUNCTION public.reject_test_cleanup()")
    with pytest.raises(DBAPIError):
        await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True))
    assert await x.c.fetchval('SELECT count(*) FROM public.audit_events') == 1
    assert await x.c.fetchval('SELECT count(*) FROM public.auth_sessions') == 1
    assert await x.c.fetchval('SELECT activity_history_from FROM public.supervision_state') is None


@pytest.mark.asyncio
async def test_row_contention_has_a_lock_deadline_without_skipping_data(maintenance):
    x = maintenance
    rid = await event(x.c, occurred_at=(await x.c.fetchval('SELECT clock_timestamp()'))-timedelta(days=200))
    await x.c.execute('BEGIN')
    try:
        await x.c.fetch('SELECT id FROM public.audit_events WHERE id=$1 FOR UPDATE', rid)
        with pytest.raises(DBAPIError):
            await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True))
    finally:
        await x.c.execute('ROLLBACK')
    assert await x.c.fetchval('SELECT count(*) FROM public.audit_events') == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('identity', ['writer', 'owner', 'mixed', 'business_delete', 'business_insert', 'schema_create', 'column_update'])
async def test_cleanup_rejects_application_owner_and_overprivileged_maintenance_credentials(maintenance, identity):
    x = maintenance
    sessions = x.sessions
    if identity == 'writer': sessions = x.db.sessions
    elif identity == 'owner': sessions = x.db.admin_sessions
    elif identity == 'mixed': await x.c.execute(f'GRANT elettra_audit_writer TO {MAINTENANCE}')
    elif identity == 'business_delete': await x.c.execute(f'GRANT DELETE ON public.users TO {MAINTENANCE}')
    elif identity == 'business_insert': await x.c.execute(f'GRANT INSERT ON public.users TO {MAINTENANCE}')
    elif identity == 'schema_create': await x.c.execute(f'GRANT CREATE ON SCHEMA public TO {MAINTENANCE}')
    elif identity == 'column_update': await x.c.execute(f'GRANT UPDATE (action) ON public.audit_events TO {MAINTENANCE}')
    with pytest.raises(CleanupError, match='dedicated restricted'):
        await cleanup_supervision(sessions, SupervisionSettings(), CleanupOptions(apply=True))


@pytest.mark.asyncio
async def test_a_later_batch_failure_preserves_acknowledged_earlier_commits(maintenance):
    x = maintenance
    now = await x.c.fetchval('SELECT clock_timestamp()')
    oldest = await event(x.c, occurred_at=now-timedelta(days=203))
    blocked = await event(x.c, occurred_at=now-timedelta(days=202))
    newest = await event(x.c, occurred_at=now-timedelta(days=201))
    await x.c.execute(f"CREATE FUNCTION public.reject_second_cleanup_batch() RETURNS trigger LANGUAGE plpgsql AS $$ "
                      f"BEGIN IF OLD.id='{blocked}'::uuid THEN RAISE EXCEPTION 'second batch failure'; END IF; RETURN OLD; END; $$; "
                      "CREATE TRIGGER reject_second_cleanup_batch BEFORE DELETE ON public.audit_events "
                      "FOR EACH ROW EXECUTE FUNCTION public.reject_second_cleanup_batch()")
    with pytest.raises(DBAPIError):
        await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True, batch_size=1))
    assert set(await x.c.fetchval('SELECT array_agg(id) FROM public.audit_events')) == {blocked, newest}
    assert not await x.c.fetchval('SELECT EXISTS(SELECT FROM public.audit_events WHERE id=$1)', oldest)


@pytest.mark.asyncio
async def test_cli_preview_and_apply_use_real_maintenance_credentials_and_shared_policy(maintenance):
    import asyncio
    import json
    from pathlib import Path
    from test_supervision_cleanup_cli import command
    x = maintenance
    await event(x.c, occurred_at=(await x.c.fetchval('SELECT clock_timestamp()'))-timedelta(days=200))
    dsn = x.sessions.kw['bind'].url.render_as_string(hide_password=False)
    config = Path(__file__).resolve().parents[1]/'config/elettra-config.image.yaml'
    preview = await asyncio.to_thread(command, dsn=dsn, config=config)
    assert preview.returncode == 0, preview.stderr
    assert json.loads(preview.stdout)['apply'] is False
    assert await x.c.fetchval('SELECT count(*) FROM public.audit_events') == 1
    applied = await asyncio.to_thread(command, ['--apply'], dsn=dsn, config=config)
    assert applied.returncode == 0, applied.stderr
    assert json.loads(applied.stdout)['counts']['activity'] == 1
    assert await x.c.fetchval('SELECT count(*) FROM public.audit_events') == 0


@pytest.mark.asyncio
async def test_restore_revocation_requires_ack_and_records_each_session_atomically(maintenance):
    from pathlib import Path
    from asyncpg.exceptions import RaiseError
    x = maintenance
    sql = (Path(__file__).resolve().parents[1]/'ops/revoke_restored_sessions.sql').read_text()
    now = await x.c.fetchval('SELECT clock_timestamp()')
    first = await session_row(x, now, expires=now+timedelta(days=1))
    second = await session_row(x, now, expires=now+timedelta(days=1))
    with pytest.raises(RaiseError, match='acknowledgement'):
        try: await x.c.execute(sql)
        finally: await x.c.execute('ROLLBACK')
    assert await x.c.fetchval('SELECT count(*) FROM public.auth_sessions WHERE ended_at IS NULL') == 2
    await x.c.execute("SET elettra.restore_ack='revoke-restored-sessions'")
    await x.c.execute(sql)
    assert await x.c.fetchval("SELECT count(*) FROM public.auth_sessions WHERE end_reason='operator_revoked'") == 2
    events = await x.c.fetch("SELECT * FROM public.audit_events WHERE reason_code='operator_restore'")
    assert {row['resource_id'] for row in events} == {first, second}
    assert len({row['operation_id'] for row in events}) == 1
    await x.c.execute(sql)
    assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE reason_code='operator_restore'") == 2


@pytest.mark.asyncio
async def test_restore_revocation_rejects_runtime_and_rolls_back_without_an_audit(maintenance):
    from pathlib import Path
    from asyncpg.exceptions import RaiseError
    x = maintenance
    sql = (Path(__file__).resolve().parents[1]/'ops/revoke_restored_sessions.sql').read_text()
    now = await x.c.fetchval('SELECT clock_timestamp()')
    rid = await session_row(x, now, expires=now+timedelta(days=1))
    import asyncpg
    dsn = x.db.sessions.kw['bind'].url.render_as_string(hide_password=False).replace('postgresql+asyncpg://','postgresql://',1)
    driver = await asyncpg.connect(dsn)
    try:
        await driver.execute("SET elettra.restore_ack='revoke-restored-sessions'")
        with pytest.raises(RaiseError, match='migration owner'):
            try: await driver.execute(sql)
            finally: await driver.execute('ROLLBACK')
    finally:
        await driver.close()
    await x.c.execute("CREATE FUNCTION public.reject_restore_audit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'restore audit failure'; END; $$; "
                      "CREATE TRIGGER reject_restore_audit BEFORE INSERT ON public.audit_events FOR EACH ROW EXECUTE FUNCTION public.reject_restore_audit()")
    await x.c.execute("SET elettra.restore_ack='revoke-restored-sessions'")
    with pytest.raises(RaiseError, match='restore audit failure'):
        try: await x.c.execute(sql)
        finally: await x.c.execute('ROLLBACK')
    assert await x.c.fetchval('SELECT ended_at FROM public.auth_sessions WHERE id=$1', rid) is None
    assert await x.c.fetchval('SELECT activity_history_from FROM public.supervision_state') is None


@pytest.mark.asyncio
async def test_history_floors_are_monotonic_and_unwritable_by_the_application(maintenance):
    from asyncpg.exceptions import CheckViolationError, InsufficientPrivilegeError
    x = maintenance
    now = await x.c.fetchval('SELECT clock_timestamp()')
    await x.c.execute(f'SET ROLE {MAINTENANCE}')
    try:
        await x.c.execute('UPDATE public.supervision_state SET activity_history_from=$1,security_history_from=$1,sessions_history_from=$1', now-timedelta(days=30))
        with pytest.raises(CheckViolationError):
            await x.c.execute('UPDATE public.supervision_state SET activity_history_from=$1', now-timedelta(days=31))
        with pytest.raises(CheckViolationError):
            await x.c.execute('UPDATE public.supervision_state SET security_history_from=NULL')
    finally:
        await x.c.execute('RESET ROLE')
    await x.c.execute(f'SET ROLE {RUNTIME}')
    try:
        with pytest.raises(InsufficientPrivilegeError):
            await x.c.execute('UPDATE public.supervision_state SET sessions_history_from=$1', now)
    finally:
        await x.c.execute('RESET ROLE')


@pytest.mark.asyncio
async def test_missing_history_migration_prevents_deletion(maintenance):
    x = maintenance
    await event(x.c, occurred_at=(await x.c.fetchval('SELECT clock_timestamp()'))-timedelta(days=200))
    await x.c.execute('ALTER TABLE public.supervision_state DROP COLUMN activity_history_from')
    with pytest.raises(RuntimeError, match='015_supervision_history_floors'):
        await cleanup_supervision(x.sessions, SupervisionSettings(), CleanupOptions(apply=True))
    assert await x.c.fetchval('SELECT count(*) FROM public.audit_events') == 1
