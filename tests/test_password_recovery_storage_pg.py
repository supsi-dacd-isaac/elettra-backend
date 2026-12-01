"""SQL-017 regressions: guarded disposable databases, never an application DB."""

from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import asyncio
import os
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.password_recovery_storage import validate_password_recovery_storage
from app.core.supervision_schema import validate_supervision_schema
from app.models import PasswordRecoveryJobs, PasswordResetTokens
from test_support.database_preservation import database_snapshot, assert_database_preserved
from test_supervision_schema_pg import database, disposable_dsn, seed_owner, preflight, event, RECOVERY_MIGRATION, GLOBAL_MIGRATION, RUNTIME
from test_global_supervisor_schema_pg import legacy

TABLES = ('password_recovery_jobs', 'password_reset_tokens')


async def migrate(c):
    try:
        await c.execute(RECOVERY_MIGRATION.read_text())
    except BaseException:
        if c.is_in_transaction():
            await c.execute('ROLLBACK')
        raise


@pytest_asyncio.fixture
async def recovery(database):
    await migrate(database.connection)
    return database


async def job(c, user=None, *, purpose='reset_link', created=None, **overrides):
    created = created or await c.fetchval('SELECT clock_timestamp()')
    values = dict(user_id=user, purpose=purpose, created_at=created, expires_at=created + timedelta(minutes=15),
                  payload_ciphertext=b'x' * 4112, payload_nonce=b'n' * 12, encryption_key_version='Test-K1')
    values.update(overrides)
    return await c.fetchrow(f'INSERT INTO public.password_recovery_jobs ({",".join(values)}) '
                           f'VALUES ({",".join(f"${n}" for n in range(1,len(values)+1))}) RETURNING *', *values.values())


async def token(c, user, mail, **overrides):
    values = dict(user_id=user, job_id=mail['id'], created_at=mail['created_at'], expires_at=mail['expires_at'],
                  token_hash=uuid4().bytes + uuid4().bytes, credential_binding=b'b' * 32, binding_key_version='Test-K1')
    values.update(overrides)
    return await c.fetchrow(f'INSERT INTO public.password_reset_tokens ({",".join(values)}) '
                           f'VALUES ({",".join(f"${n}" for n in range(1,len(values)+1))}) RETURNING *', *values.values())


async def claim(c, id):
    return await c.fetchrow("UPDATE public.password_recovery_jobs SET state='processing',attempt_count=attempt_count+1,"
                           "lease_id=$2,lease_started_at=clock_timestamp(),"
                           "lease_expires_at=LEAST(clock_timestamp()+interval '30 seconds',expires_at) WHERE id=$1 RETURNING *", id, uuid4())


async def finish(c, id, state='discarded'):
    return await c.fetchrow('UPDATE public.password_recovery_jobs SET state=$2,completed_at=clock_timestamp(),'
                           'payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL,'
                           'lease_id=NULL,lease_started_at=NULL,lease_expires_at=NULL WHERE id=$1 RETURNING *', id, state)


@asynccontextmanager
async def service(db, principal):
    c = db.connection
    role = 'elettra_recovery_test_' + principal
    await c.execute(f"DROP ROLE IF EXISTS {role}; CREATE ROLE {role} LOGIN PASSWORD 'local-only-recovery-tests'; GRANT elettra_recovery_{principal} TO {role}")
    url = make_url(disposable_dsn(os.environ['SUPERVISION_TEST_DATABASE_URL'])).set(
        drivername='postgresql+asyncpg', username=role, password='local-only-recovery-tests')
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_disabled_recovery_accepts_016_but_enabled_requires_017(database):
    await preflight(database)
    async with database.sessions() as session:
        with pytest.raises(RuntimeError, match='017'):
            await validate_supervision_schema(session, password_recovery_enabled=True)
    for table in TABLES:
        assert await database.connection.fetchval('SELECT to_regclass($1)', 'public.' + table) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('global_supervisor', [False, True])
async def test_017_preserves_every_existing_typed_value_and_reapplies_without_changes(legacy, global_supervisor):
    db, agency, user, sid = legacy
    c = db.connection
    await c.execute(GLOBAL_MIGRATION.read_text())
    if global_supervisor:
        await c.execute("UPDATE public.users SET role='supervisor',company_id=NULL WHERE id=$1", user)
    before = await database_snapshot(c)
    await migrate(c)
    after = await database_snapshot(c)
    comparison = await database_snapshot(c, projection=before)
    added = [key for key in comparison['foreign_keys'] if key['name'] in TABLES and key['schema'] == 'public']
    assert {key['conname'] for key in added} == {'password_recovery_jobs_user_fkey', 'password_reset_tokens_user_fkey', 'password_reset_tokens_job_context_fkey'}
    comparison['foreign_keys'] = [key for key in comparison['foreign_keys'] if key not in added]
    assert_database_preserved(before, comparison, new_empty_tables=['public.' + name for name in TABLES])
    await preflight(db)
    await migrate(c)
    assert_database_preserved(after, await database_snapshot(c))


@pytest.mark.asyncio
async def test_disabled_017_and_enabled_api_use_read_only_preflight_without_implicit_grants(recovery):
    db = recovery
    await preflight(db)
    async with db.sessions() as session:
        with pytest.raises(RuntimeError, match='recovery (select|insert|update)'):
            await validate_supervision_schema(session, password_recovery_enabled=True)
    await db.connection.execute(f'GRANT elettra_recovery_api TO {RUNTIME}')
    async with db.sessions() as session:
        async with session.begin():
            await session.execute(text('SET TRANSACTION READ ONLY'))
            await validate_supervision_schema(session, password_recovery_enabled=True)
            assert (await session.scalar(select(PasswordRecoveryJobs.id).limit(1))) is None
    assert await db.connection.fetchval('SELECT count(*) FROM public.password_reset_tokens') == 0


@pytest.mark.asyncio
async def test_reapplication_preserves_populated_queue_and_prepared_or_consumed_tokens(recovery):
    c = recovery.connection
    _, user = await seed_owner(c)
    queued = await job(c, user)
    await token(c, user, queued)
    prepared = await job(c, user)
    await claim(c, prepared['id'])
    await c.execute('UPDATE public.password_recovery_jobs SET prepared_at=clock_timestamp(),payload_ciphertext=$2 WHERE id=$1', prepared['id'], b'p'*4112)
    used = await token(c, user, prepared)
    await c.execute('UPDATE public.password_reset_tokens SET consumed_at=clock_timestamp() WHERE id=$1', used['id'])
    await finish(c, prepared['id'], 'sent')
    before = await database_snapshot(c)
    await migrate(c)
    assert_database_preserved(before, await database_snapshot(c))
    await preflight(recovery)


@pytest.mark.asyncio
@pytest.mark.parametrize('principal', ['worker', 'maintainer'])
async def test_worker_and_cleanup_have_only_their_effective_column_grants(recovery, principal):
    c = recovery.connection
    _, user = await seed_owner(c)
    mail = await job(c, user)
    link = await token(c, user, mail)
    async with service(recovery, principal) as sessions:
        async with sessions() as session:
            await validate_password_recovery_storage(session, principal=principal)
            await session.rollback()
        role = 'elettra_recovery_test_' + principal
        await c.execute(f'SET ROLE {role}')
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.execute("UPDATE public.users SET password_hash='different' WHERE id=$1", user)
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.execute('UPDATE public.password_reset_tokens SET consumed_at=clock_timestamp() WHERE id=$1', link['id'])
            if principal == 'maintainer':
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await c.fetchval('SELECT payload_ciphertext FROM public.password_recovery_jobs LIMIT 1')
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await c.fetchval('SELECT token_hash FROM public.password_reset_tokens LIMIT 1')
                assert await c.fetchval('SELECT id FROM public.password_recovery_jobs LIMIT 1') == mail['id']
        finally:
            await c.execute('RESET ROLE')


@pytest.mark.asyncio
@pytest.mark.parametrize('values', [
    {'payload_ciphertext': b'plaintext'}, {'payload_nonce': b'short'}, {'encryption_key_version': 'bad:key'},
    {'state': 'unexpected'}, {'state': 'sent'}, {'attempt_count': 4}, {'attempt_count': 3},
    {'payload_ciphertext': None}, {'purpose': 'password_changed_notice'},
    {'expires_at': datetime.max.replace(tzinfo=timezone.utc)},
])
async def test_invalid_queue_payload_or_lifecycle_is_rejected(recovery, values):
    with pytest.raises(asyncpg.CheckViolationError):
        await job(recovery.connection, **values)


@pytest.mark.asyncio
@pytest.mark.parametrize('values', [
    {'token_hash': b'short'}, {'credential_binding': b'short'}, {'binding_key_version': 'bad:key'},
    {'purpose': 'password_changed_notice'},
])
async def test_invalid_digest_binding_or_purpose_is_rejected(recovery, values):
    c = recovery.connection
    _, user = await seed_owner(c)
    mail = await job(c, user)
    with pytest.raises(asyncpg.CheckViolationError):
        await token(c, user, mail, **values)


@pytest.mark.asyncio
async def test_token_cannot_target_another_user_job_or_extend_request_expiry(recovery):
    c = recovery.connection
    _, user = await seed_owner(c)
    _, other = await seed_owner(c)
    mail = await job(c, user)
    notice = await job(c, user, purpose='password_changed_notice')
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await token(c, other, mail)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await token(c, user, notice)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await token(c, user, mail, created_at=mail['created_at']+timedelta(seconds=1), expires_at=mail['expires_at']+timedelta(seconds=1))
    original = await token(c, user, mail)
    other_mail = await job(c, user)
    with pytest.raises(asyncpg.UniqueViolationError):
        await token(c, user, other_mail, token_hash=original['token_hash'])
    with pytest.raises(asyncpg.UniqueViolationError):
        await token(c, user, mail)


@pytest.mark.asyncio
async def test_token_identity_and_consumption_are_one_way_and_concurrent_updates_have_one_winner(recovery):
    c = recovery.connection
    _, user = await seed_owner(c)
    mail = await job(c, user)
    link = await token(c, user, mail)
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute('UPDATE public.password_reset_tokens SET expires_at=expires_at+interval \'1 second\' WHERE id=$1', link['id'])
    async def consume():
        conn = await asyncpg.connect(disposable_dsn(os.environ['SUPERVISION_TEST_DATABASE_URL']))
        try:
            return await conn.fetchval('UPDATE public.password_reset_tokens SET consumed_at=clock_timestamp() '
                                      'WHERE id=$1 AND consumed_at IS NULL AND invalidated_at IS NULL RETURNING id', link['id'])
        finally:
            await conn.close()
    results = await asyncio.gather(consume(), consume())
    assert sum(result is not None for result in results) == 1
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute('UPDATE public.password_reset_tokens SET consumed_at=NULL WHERE id=$1', link['id'])
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute('UPDATE public.password_reset_tokens SET invalidated_at=clock_timestamp() WHERE id=$1', link['id'])


@pytest.mark.asyncio
async def test_job_claim_prepare_cancel_and_secret_erasure_are_guarded(recovery):
    c = recovery.connection
    _, user = await seed_owner(c)
    mail = await job(c, user)
    claimed = await claim(c, mail['id'])
    assert claimed['attempt_count'] == 1
    with pytest.raises(asyncpg.CheckViolationError):
        await claim(c, mail['id'])
    await c.execute('UPDATE public.password_recovery_jobs SET prepared_at=clock_timestamp(),payload_ciphertext=$2 WHERE id=$1', mail['id'], b'p'*4112)
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute('UPDATE public.password_recovery_jobs SET payload_ciphertext=$2 WHERE id=$1', mail['id'], b'q'*4112)
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute("UPDATE public.password_recovery_jobs SET state='sent',completed_at=clock_timestamp(),lease_id=NULL,lease_started_at=NULL,lease_expires_at=NULL WHERE id=$1", mail['id'])
    closed = await finish(c, mail['id'])
    assert closed['payload_ciphertext'] is closed['payload_nonce'] is closed['encryption_key_version'] is None
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute("UPDATE public.password_recovery_jobs SET state='queued' WHERE id=$1", mail['id'])


@pytest.mark.asyncio
@pytest.mark.parametrize('attempts', [1, 3])
async def test_expired_worker_lease_is_reclaimed_or_finalized_without_extra_attempts(recovery, attempts):
    c = recovery.connection
    _, user = await seed_owner(c)
    now = await c.fetchval('SELECT clock_timestamp()')
    old_lease = uuid4()
    mail = await job(c, user, created=now-timedelta(minutes=2), state='processing', attempt_count=attempts,
                     lease_id=old_lease, lease_started_at=now-timedelta(seconds=60),
                     lease_expires_at=now-timedelta(seconds=30), prepared_at=now-timedelta(seconds=90))
    if attempts < 3:
        resumed = await claim(c, mail['id'])
        assert resumed['attempt_count'] == attempts+1 and resumed['lease_id'] != old_lease
        assert resumed['payload_ciphertext'] == mail['payload_ciphertext']
        assert resumed['expires_at'] == mail['expires_at']
        stale_result = await c.fetchval('UPDATE public.password_recovery_jobs SET prepared_at=prepared_at WHERE id=$1 AND lease_id=$2 RETURNING id', mail['id'], old_lease)
        assert stale_result is None
        await finish(c, mail['id'], 'sent')
    else:
        with pytest.raises(asyncpg.CheckViolationError):
            await claim(c, mail['id'])
        closed = await finish(c, mail['id'], 'failed')
        assert closed['attempt_count'] == 3 and closed['payload_ciphertext'] is None


@pytest.mark.asyncio
async def test_cleanup_cannot_delete_live_links_but_user_deletion_preserves_audit_history(recovery):
    c = recovery.connection
    _, user = await seed_owner(c)
    mail = await job(c, user)
    link = await token(c, user, mail)
    eid = await event(c, owner_user_id=user)
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute('DELETE FROM public.password_reset_tokens WHERE id=$1', link['id'])
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute('DELETE FROM public.password_recovery_jobs WHERE id=$1', mail['id'])
    await c.execute('DELETE FROM public.users WHERE id=$1', user)
    assert await c.fetchval('SELECT id FROM public.audit_events WHERE id=$1', eid) == eid
    assert await c.fetchval('SELECT count(*) FROM public.password_reset_tokens') == 0
    assert await c.fetchval('SELECT count(*) FROM public.password_recovery_jobs') == 0


@pytest.mark.asyncio
async def test_cleanup_principal_can_purge_expired_jobs_and_tokens_without_reading_secrets(recovery):
    c = recovery.connection
    _, user = await seed_owner(c)
    now = await c.fetchval('SELECT clock_timestamp()')
    mail = await job(c, user, created=now-timedelta(minutes=16))
    await token(c, user, mail)
    async with service(recovery, 'maintainer'):
        await c.execute('SET ROLE elettra_recovery_test_maintainer')
        try:
            await c.execute('DELETE FROM public.password_recovery_jobs WHERE expires_at <= clock_timestamp()')
        finally:
            await c.execute('RESET ROLE')
    assert await c.fetchval('SELECT count(*) FROM public.password_reset_tokens') == 0
    assert await c.fetchval('SELECT id FROM public.users WHERE id=$1', user) == user


@pytest.mark.asyncio
async def test_api_can_enqueue_and_cancel_but_cannot_read_ciphertext_or_mint_tokens(recovery):
    c = recovery.connection
    _, user = await seed_owner(c)
    now = await c.fetchval('SELECT clock_timestamp()')
    await c.execute('SET ROLE elettra_recovery_api')
    try:
        id = await c.fetchval("INSERT INTO public.password_recovery_jobs(user_id,purpose,created_at,expires_at,payload_ciphertext,payload_nonce,encryption_key_version) "
                              "VALUES($1,'reset_link',$2,$3,$4,$5,'Test-K1') RETURNING id", user, now, now+timedelta(minutes=15), b'x'*4112, b'n'*12)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await c.fetchval('SELECT payload_ciphertext FROM public.password_recovery_jobs WHERE id=$1', id)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await c.execute('INSERT INTO public.password_reset_tokens DEFAULT VALUES')
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await c.execute('TRUNCATE public.password_recovery_jobs CASCADE')
        await c.execute("UPDATE public.password_recovery_jobs SET state='discarded',completed_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=$1", id)
        assert await c.fetchval('SELECT state FROM public.password_recovery_jobs WHERE id=$1', id) == 'discarded'
    finally:
        await c.execute('RESET ROLE')


@pytest.mark.asyncio
async def test_enabled_api_rejects_excess_permissions_inherited_from_existing_audit_group(recovery):
    await recovery.connection.execute(f'GRANT elettra_recovery_api TO {RUNTIME}; GRANT UPDATE(token_hash) ON public.password_reset_tokens TO elettra_audit_writer')
    async with recovery.sessions() as session:
        with pytest.raises(RuntimeError, match='recovery update current.password_reset_tokens.token_hash'):
            await validate_supervision_schema(session, password_recovery_enabled=True)


@pytest.mark.asyncio
async def test_worker_rejects_elevated_capabilities_reachable_through_another_role(recovery):
    c = recovery.connection
    async with service(recovery, 'worker') as sessions:
        await c.execute('CREATE ROLE elettra_recovery_test_elevated NOLOGIN CREATEDB; GRANT elettra_recovery_test_elevated TO elettra_recovery_test_worker')
        try:
            async with sessions() as session:
                with pytest.raises(RuntimeError, match='unsafe recovery role current'):
                    await validate_password_recovery_storage(session, principal='worker')
        finally:
            await c.execute('REVOKE elettra_recovery_test_elevated FROM elettra_recovery_test_worker; DROP ROLE elettra_recovery_test_elevated')


@pytest.mark.asyncio
@pytest.mark.parametrize('damage,expected', [
    ('DROP INDEX public.password_recovery_jobs_ready_idx', 'ready_idx'),
    ("ALTER TABLE public.password_reset_tokens DROP CONSTRAINT password_reset_tokens_key_check; ALTER TABLE public.password_reset_tokens ADD CONSTRAINT password_reset_tokens_key_check CHECK (binding_key_version ~ '^[a-za-z0-9_-]{1,32}$'::text)", 'key_check'),
    ('ALTER TABLE public.password_recovery_jobs DROP CONSTRAINT password_recovery_jobs_payload_check; ALTER TABLE public.password_recovery_jobs ADD CONSTRAINT password_recovery_jobs_payload_check CHECK (true)', 'payload_check'),
    ('ALTER TABLE public.password_recovery_jobs ADD COLUMN plaintext_token text', 'recovery columns'),
    ('ALTER TABLE public.password_reset_tokens DISABLE TRIGGER password_reset_tokens_guard', 'tokens_guard'),
    ('ALTER TABLE public.password_recovery_jobs ENABLE ROW LEVEL SECURITY', 'recovery relation'),
    ('DROP TABLE public.password_reset_tokens', 'password_reset_tokens'),
    ('GRANT SELECT(payload_ciphertext) ON public.password_recovery_jobs TO elettra_recovery_maintainer', 'recovery select'),
    ('GRANT UPDATE(token_hash) ON public.password_reset_tokens TO elettra_recovery_api', 'recovery update'),
    ('REVOKE UPDATE(consumed_at) ON public.password_reset_tokens FROM elettra_recovery_api', 'recovery update'),
    ('GRANT UPDATE(password_hash) ON public.users TO elettra_recovery_worker', 'recovery update'),
    ('GRANT SELECT(payload_ciphertext) ON public.password_recovery_jobs TO PUBLIC', 'recovery select'),
])
async def test_partial_or_drifted_017_is_rejected_even_when_recovery_is_disabled(recovery, damage, expected):
    await recovery.connection.execute(damage)
    with pytest.raises(RuntimeError, match=expected):
        await preflight(recovery)


@pytest.mark.asyncio
async def test_expanded_audit_vocabulary_rejects_wrong_category_and_keeps_old_actions(recovery):
    c = recovery.connection
    await event(c, category='security', action='auth.password_reset_requested', actor_kind='anonymous')
    await event(c, category='security', action='auth.password_reset_rejected', actor_kind='anonymous', outcome='failed')
    await event(c, action='work.created')
    with pytest.raises(asyncpg.CheckViolationError):
        await event(c, category='activity', action='auth.password_reset_requested')


@pytest.mark.asyncio
async def test_enforcement_metadata_is_validated_on_both_postgres_versions(recovery):
    c = recovery.connection
    if int(await c.fetchval('SHOW server_version_num')) >= 180000:
        await c.execute('ALTER TABLE public.password_reset_tokens DROP CONSTRAINT password_reset_tokens_digest_check; '
                        'ALTER TABLE public.password_reset_tokens ADD CONSTRAINT password_reset_tokens_digest_check '
                        'CHECK (octet_length(token_hash) = 32) NOT ENFORCED')
        with pytest.raises(RuntimeError, match='digest_check'):
            await preflight(recovery)
    else:
        assert not await c.fetchval("SELECT EXISTS(SELECT 1 FROM pg_attribute WHERE attrelid='pg_constraint'::regclass AND attname='conenforced')")
        await preflight(recovery)


@pytest.mark.asyncio
async def test_expanded_storage_with_legacy_audit_vocabulary_is_not_accepted(recovery):
    from app.core.supervision_definitions import LEGACY_AUDIT_ACTIONS, sql_text_array
    await recovery.connection.execute('ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_action_check; '
        'ALTER TABLE public.audit_events ADD CONSTRAINT audit_events_action_check CHECK (action = ANY ('+sql_text_array(LEGACY_AUDIT_ACTIONS)+'))')
    with pytest.raises(RuntimeError, match='audit_events_action_check'):
        await preflight(recovery)


@pytest.mark.asyncio
async def test_migration_refuses_partial_storage_transactionally(recovery):
    c = recovery.connection
    await c.execute('DROP TABLE public.password_reset_tokens')
    before = await database_snapshot(c)
    with pytest.raises(asyncpg.RaiseError, match='Partial'):
        await migrate(c)
    assert_database_preserved(before, await database_snapshot(c))
