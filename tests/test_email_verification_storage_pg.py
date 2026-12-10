"""Migration 018 uses only the existing guarded disposable PostgreSQL fixture."""

from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
import os

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.pool import NullPool

from app.core.email_verification_storage import validate_email_verification_storage
from app.core.supervision_schema import validate_supervision_schema
from app.models import EmailVerificationAccounts, EmailVerificationRequests
from test_support.database_preservation import database_snapshot, assert_database_preserved
from test_global_supervisor_schema_pg import legacy
from test_supervision_schema_pg import GLOBAL_MIGRATION, database, disposable_dsn, seed_owner, preflight, RUNTIME, RECOVERY_MIGRATION

MIGRATION = Path(__file__).resolve().parents[1] / 'db/migrations/018_email_verification.sql'
TABLES = ('email_verification_accounts', 'email_verification_requests', 'email_verification_jobs', 'email_verification_tokens')


async def migrate(c):
    try:
        await c.execute(MIGRATION.read_text())
    except BaseException:
        if c.is_in_transaction():
            await c.execute('ROLLBACK')
        raise


@pytest_asyncio.fixture
async def installed(database):
    c = database.connection
    await c.execute(RECOVERY_MIGRATION.read_text())
    _, user = await seed_owner(c)
    # The operator must preserve an existing supervisor and imperfect legacy email too.
    await c.execute("UPDATE public.users SET role='supervisor',company_id=NULL,email='x' WHERE id=$1", user)
    before = await database_snapshot(c)
    await migrate(c)
    return database, user, before


async def request(c, **overrides):
    created = await c.fetchval('SELECT clock_timestamp()')
    agency=await c.fetchval('SELECT id FROM public.gtfs_agencies LIMIT 1')
    values = dict(purpose='registration', agency_id=agency, requested_role='analyst', email_hash=uuid4().bytes*2,
                  binding_key_version='test-v1', payload_ciphertext=b'x'*4112,
                  payload_nonce=b'n'*12, encryption_key_version='test-v1',
                  created_at=created, expires_at=created+timedelta(hours=24))
    values.update(overrides)
    return await insert(c, 'email_verification_requests', values)


async def insert(c, table, values):
    return await c.fetchrow(f'INSERT INTO public.{table} ({",".join(values)}) VALUES ('+
                           ','.join(f'${n}' for n in range(1,len(values)+1))+') RETURNING *', *values.values())


async def job(c, req, **overrides):
    values=dict(request_id=req['id'], purpose=req['purpose'], request_created_at=req['created_at'],
                created_at=req['created_at'], expires_at=req['expires_at'],
                payload_ciphertext=b'x'*4112,payload_nonce=b'n'*12,encryption_key_version='test-v1')
    values.update(overrides)
    return await insert(c,'email_verification_jobs',values)


async def token(c, mail, **overrides):
    values=dict(request_id=mail['request_id'],job_id=mail['id'],purpose=mail['purpose'],
                token_hash=uuid4().bytes*2, credential_binding=b'b'*32,binding_key_version='test-v1',
                created_at=mail['created_at'],expires_at=mail['expires_at'])
    values.update(overrides)
    return await insert(c,'email_verification_tokens',values)


@asynccontextmanager
async def service(db, principal):
    role='elettra_verification_test_'+principal
    c=db.connection
    await c.execute(f"DROP ROLE IF EXISTS {role}; CREATE ROLE {role} LOGIN PASSWORD 'verification-local-only'; GRANT elettra_verification_{principal} TO {role}")
    url=make_url(disposable_dsn(os.environ['SUPERVISION_TEST_DATABASE_URL'])).set(drivername='postgresql+asyncpg',username=role,password='verification-local-only')
    engine=create_async_engine(url,poolclass=NullPool)
    try:
        yield async_sessionmaker(engine,expire_on_commit=False),role
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_absent_018_is_compatible_only_when_disabled(database):
    await database.connection.execute(RECOVERY_MIGRATION.read_text())
    await preflight(database)
    async with database.sessions() as s:
        with pytest.raises(RuntimeError,match='018'):
            await validate_supervision_schema(s,email_verification_enabled=True)


@pytest.mark.asyncio
async def test_migration_preserves_original_data_and_freezes_legacy_boundary(installed):
    db,user,before=installed
    c=db.connection
    after=await database_snapshot(c,projection=before)
    additions=[fk for fk in after['foreign_keys'] if fk['schema']=='public' and fk['name'] in TABLES]
    after['foreign_keys']=[fk for fk in after['foreign_keys'] if fk not in additions]
    # New table contents are intentional; every original typed value stays unchanged.
    for table in ['public.'+name for name in TABLES]:
        after['tables'].pop(table,None)
    assert_database_preserved(before,after)
    row=await c.fetchrow('SELECT * FROM public.email_verification_accounts WHERE user_id=$1',user)
    assert row['state']=='legacy_active' and row['verified_at'] is None and row['email']=='x'
    _,new=await seed_owner(c)
    populated=await database_snapshot(c)
    await migrate(c)
    assert_database_preserved(populated,await database_snapshot(c))
    assert not await c.fetchval('SELECT EXISTS(SELECT 1 FROM public.email_verification_accounts WHERE user_id=$1)',new)


@pytest.mark.asyncio
async def test_complete_018_startup_and_service_preflights_are_read_only(installed):
    db,user,_=installed
    await preflight(db)
    before=await database_snapshot(db.connection)
    for principal in ['api','worker','maintainer']:
        async with service(db,principal) as (sessions,_):
            async with sessions() as s:
                async with s.begin():
                    await s.execute(text('SET TRANSACTION READ ONLY'))
                    await validate_email_verification_storage(s,principal=principal)
    assert_database_preserved(before,await database_snapshot(db.connection))
    async with db.admin_sessions() as s:
        assert (await s.get(EmailVerificationAccounts,user)).state=='legacy_active'
        assert list(await s.scalars(select(EmailVerificationRequests)))==[]


@pytest.mark.asyncio
async def test_api_activation_requires_explicit_grants_and_does_not_grant_itself(installed):
    db,_,_=installed
    async with db.sessions() as s:
        with pytest.raises(RuntimeError,match='verification (select|insert|update)'):
            await validate_supervision_schema(s,email_verification_enabled=True)
    await db.connection.execute(f'GRANT elettra_verification_api TO {RUNTIME}')
    async with db.sessions() as s:
        await validate_supervision_schema(s,email_verification_enabled=True)


@pytest.mark.asyncio
async def test_rerun_preserves_pending_jobs_and_consumed_proofs(installed):
    db,_,_=installed;c=db.connection
    req=await request(c);mail=await job(c,req);proof=await token(c,mail)
    await c.execute('UPDATE public.email_verification_tokens SET consumed_at=clock_timestamp() WHERE id=$1',proof['id'])
    before=await database_snapshot(c)
    await migrate(c)
    assert_database_preserved(before,await database_snapshot(c))


@pytest.mark.asyncio
@pytest.mark.parametrize('damage,expected',[
    ('DROP TABLE public.email_verification_tokens','email_verification_tokens'),
    ('ALTER TABLE public.email_verification_tokens DISABLE TRIGGER email_verification_tokens_guard','trigger'),
    ('ALTER TABLE public.email_verification_requests ENABLE ROW LEVEL SECURITY','relation'),
    ('ALTER TABLE public.email_verification_jobs ADD COLUMN plaintext_email text','columns'),
    ('GRANT SELECT ON public.email_verification_tokens TO elettra_verification_maintainer','verification select'),
    ('GRANT UPDATE ON public.users TO elettra_verification_worker','verification update'),
    ('GRANT CREATE ON SCHEMA public TO elettra_verification_worker','unsafe verification role'),
    ('ALTER ROLE elettra_verification_api LOGIN','unsafe verification role'),
    ('GRANT SELECT (email) ON public.users TO elettra_verification_worker WITH GRANT OPTION','unsafe verification role'),
    ('ALTER FUNCTION public.guard_email_verification_tokens() SECURITY DEFINER','trigger'),
    ('ALTER TABLE public.email_verification_tokens DROP CONSTRAINT email_verification_tokens_binding_check','constraint'),
])
async def test_drift_fails_even_when_verification_disabled(installed,damage,expected):
    db,_,_=installed
    try:
        await db.connection.execute(damage)
        with pytest.raises(RuntimeError,match=expected):await preflight(db)
    finally:
        if damage == 'ALTER ROLE elettra_verification_api LOGIN':
            await db.connection.execute('ALTER ROLE elettra_verification_api NOLOGIN')


@pytest.mark.asyncio
async def test_partial_installation_is_refused_without_reseeding(installed):
    db,_,_=installed;c=db.connection
    await c.execute('DROP TABLE public.email_verification_tokens')
    before=await database_snapshot(c)
    with pytest.raises(asyncpg.RaiseError,match='Partial'):await migrate(c)
    assert_database_preserved(before,await database_snapshot(c))


@pytest.mark.asyncio
@pytest.mark.parametrize('overrides',[
    {'purpose':'reset_link'}, {'requested_role':'supervisor'}, {'requested_role':None}, {'agency_id':None}, {'email_hash':b'short'},
    {'payload_ciphertext':b'plaintext'}, {'payload_nonce':b'n'}, {'binding_key_version':'unsafe key'},
    {'purpose':'email_change','user_id':None,'requested_role':None},
    {'purpose':'invitation','requested_role':'admin','inviter_id':None},
])
async def test_request_constraints_reject_wrong_purpose_identity_or_payload(installed,overrides):
    db,_,_=installed
    with pytest.raises(asyncpg.CheckViolationError):await request(db.connection,**overrides)


@pytest.mark.asyncio
async def test_reissue_cannot_extend_intent_or_retarget_token(installed):
    db,_,_=installed;c=db.connection
    req=await request(c);later=await c.fetchval('SELECT clock_timestamp()')
    mail=await job(c,req,created_at=later)
    proof=await token(c,mail)
    assert proof['expires_at']==req['expires_at']
    with pytest.raises(asyncpg.CheckViolationError):
        await job(c,req,expires_at=req['expires_at']+timedelta(seconds=1))
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute('UPDATE public.email_verification_tokens SET request_id=$2 WHERE id=$1',proof['id'],uuid4())
    second=await job(c,req)
    with pytest.raises(asyncpg.ForeignKeyViolationError):await token(c,second,purpose='email_change')
    with pytest.raises(asyncpg.UniqueViolationError):await token(c,mail)


@pytest.mark.asyncio
async def test_notice_cannot_mint_a_verification_proof(installed):
    db,user,_=installed;c=db.connection
    req=await request(c,purpose='email_change',user_id=user,requested_role=None,credential_binding=b'b'*32)
    mail=await job(c,req,delivery_kind='email_changed_notice')
    with pytest.raises(asyncpg.ForeignKeyViolationError):await token(c,mail)


@pytest.mark.asyncio
async def test_tokens_are_single_use_and_live_data_cannot_be_cleaned(installed):
    db,_,_=installed;c=db.connection
    req=await request(c);mail=await job(c,req);proof=await token(c,mail)
    for table,row in [('requests',req),('jobs',mail),('tokens',proof)]:
        with pytest.raises(asyncpg.CheckViolationError):await c.execute('DELETE FROM public.email_verification_'+table+' WHERE id=$1',row['id'])
    await c.execute('UPDATE public.email_verification_tokens SET consumed_at=clock_timestamp() WHERE id=$1',proof['id'])
    with pytest.raises(asyncpg.CheckViolationError):await c.execute('UPDATE public.email_verification_tokens SET consumed_at=NULL WHERE id=$1',proof['id'])
    with pytest.raises(asyncpg.CheckViolationError):await c.execute('UPDATE public.email_verification_requests SET expires_at=expires_at+interval \'1 hour\' WHERE id=$1',req['id'])
    await c.execute('UPDATE public.email_verification_requests SET invalidated_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=$1',req['id'])
    await c.execute('DELETE FROM public.email_verification_requests WHERE id=$1',req['id'])
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_jobs')==0
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_tokens')==0


@pytest.mark.asyncio
async def test_public_api_worker_and_maintenance_cannot_cross_storage_boundaries(installed):
    db,user,_=installed;c=db.connection
    req=await request(c);mail=await job(c,req);proof=await token(c,mail)
    for principal,commands in {
      'api':["SELECT payload_ciphertext FROM public.email_verification_jobs",'DELETE FROM public.email_verification_requests',"UPDATE public.email_verification_jobs SET attempt_count=1"],
      'worker':["UPDATE public.users SET password_hash='forbidden'",'UPDATE public.email_verification_tokens SET consumed_at=clock_timestamp()',"INSERT INTO public.email_verification_requests DEFAULT VALUES"],
      'maintainer':['SELECT token_hash FROM public.email_verification_tokens','SELECT payload_ciphertext FROM public.email_verification_requests','SELECT email FROM public.users'],
    }.items():
        async with service(db,principal) as (_,role):
            await c.execute(f'SET ROLE {role}')
            try:
                for command in commands:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):await c.execute(command)
            finally:await c.execute('RESET ROLE')
    async with service(db,'api') as (_,role):
        await c.execute(f'SET ROLE {role}')
        try:
            with pytest.raises(asyncpg.CheckViolationError,match='Legacy'):
                await c.execute("INSERT INTO public.email_verification_accounts(user_id,email,state) VALUES($1,'x','legacy_active')",user)
            with pytest.raises(asyncpg.CheckViolationError,match='Operator'):
                await c.execute("UPDATE public.email_verification_accounts SET state='operator_exempt' WHERE user_id=$1",user)
        finally:await c.execute('RESET ROLE')


@pytest.mark.asyncio
async def test_018_preserves_work_sessions_history_custom_types_and_every_role(legacy):
    db,agency,user,sid=legacy;c=db.connection
    await c.execute(GLOBAL_MIGRATION.read_text())
    await c.execute(RECOVERY_MIGRATION.read_text())
    for role in ['admin','viewer','supervisor']:
        _,owner=await seed_owner(c)
        await c.execute('UPDATE public.users SET role=$2,company_id=CASE WHEN $2=\'supervisor\' THEN NULL ELSE company_id END WHERE id=$1',owner,role)
    before=await database_snapshot(c)
    await migrate(c)
    after=await database_snapshot(c,projection=before)
    after['foreign_keys']=[fk for fk in after['foreign_keys'] if not (fk['schema']=='public' and fk['name'] in TABLES)]
    for name in TABLES:after['tables'].pop('public.'+name,None)
    assert_database_preserved(before,after)
    rows=await c.fetch('SELECT u.role,e.state,e.verified_at,e.email=u.email AS same FROM public.users u JOIN public.email_verification_accounts e ON e.user_id=u.id')
    assert {row['role'] for row in rows}=={'analyst','admin','viewer','supervisor'}
    assert all(row['same'] and row['state']=='legacy_active' and row['verified_at'] is None for row in rows)
    assert await c.fetchval('SELECT id FROM public.auth_sessions WHERE user_id=$1',user)==sid


@pytest.mark.asyncio
async def test_maintainer_cannot_cancel_a_live_intent_and_can_purge_expired_secrets(installed):
    db,_,_=installed;c=db.connection
    live=await request(c)
    past=await c.fetchval("SELECT clock_timestamp()-interval '25 hours'")
    expired=await request(c,created_at=past,expires_at=past+timedelta(hours=24))
    async with service(db,'maintainer') as (_,role):
        await c.execute(f'SET ROLE {role}')
        try:
            with pytest.raises(asyncpg.CheckViolationError,match='Maintenance'):
                await c.execute('UPDATE public.email_verification_requests SET invalidated_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=$1',live['id'])
            await c.execute('UPDATE public.email_verification_requests SET invalidated_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=$1',expired['id'])
            await c.execute('DELETE FROM public.email_verification_requests WHERE id=$1',expired['id'])
        finally:await c.execute('RESET ROLE')
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_requests')==1


@pytest.mark.asyncio
async def test_finalization_rejects_future_timestamps_and_identity_reuse(installed):
    db,user,_=installed;c=db.connection
    req=await request(c);mail=await job(c,req);proof=await token(c,mail)
    with pytest.raises(asyncpg.CheckViolationError,match='future'):
        await c.execute("UPDATE public.email_verification_tokens SET consumed_at=clock_timestamp()+interval '1 hour' WHERE id=$1",proof['id'])
    _,new=await seed_owner(c)
    with pytest.raises(asyncpg.CheckViolationError,match='match'):
        await c.execute("INSERT INTO public.email_verification_accounts(user_id,email,state,verified_at) VALUES($1,'wrong@example.invalid','verified_active',clock_timestamp())",new)
    actual=await c.fetchval('SELECT email FROM public.users WHERE id=$1',new)
    await c.execute("INSERT INTO public.email_verification_accounts(user_id,email,state,verified_at) VALUES($1,$2,'verified_active',clock_timestamp())",new,actual)
    assert await c.fetchval('SELECT verified_at IS NOT NULL FROM public.email_verification_accounts WHERE user_id=$1',new)


@pytest.mark.asyncio
async def test_foreign_key_cascades_do_not_block_legitimate_account_deletion(installed):
    db,user,_=installed;c=db.connection
    req=await request(c,purpose='email_change',user_id=user,requested_role=None,credential_binding=b'b'*32)
    mail=await job(c,req);await token(c,mail)
    await c.execute('DELETE FROM public.users WHERE id=$1',user)
    for table in TABLES:assert await c.fetchval('SELECT count(*) FROM public.'+table)==0


@pytest.mark.asyncio
async def test_concurrent_token_finalization_allows_only_one_commit(installed):
    import asyncio
    db,_,_=installed;c=db.connection
    req=await request(c);mail=await job(c,req);proof=await token(c,mail)
    async def consume():
        other=await asyncpg.connect(disposable_dsn(os.environ['SUPERVISION_TEST_DATABASE_URL']))
        try:
            return await other.fetchval('UPDATE public.email_verification_tokens SET consumed_at=clock_timestamp() WHERE id=$1 AND consumed_at IS NULL AND invalidated_at IS NULL RETURNING id',proof['id'])
        finally:await other.close()
    results=await asyncio.gather(consume(),consume())
    assert sum(value==proof['id'] for value in results)==1


@pytest.mark.asyncio
async def test_job_lease_and_prepared_payload_cannot_be_stolen_or_replaced(installed):
    db,_,_=installed;c=db.connection
    req=await request(c);mail=await job(c,req)
    await c.execute("UPDATE public.email_verification_jobs SET state='processing',attempt_count=1,lease_id=$2,lease_started_at=clock_timestamp(),lease_expires_at=clock_timestamp()+interval '30 seconds' WHERE id=$1",mail['id'],uuid4())
    with pytest.raises(asyncpg.CheckViolationError,match='claim'):
        await c.execute("UPDATE public.email_verification_jobs SET attempt_count=2,lease_id=$2 WHERE id=$1",mail['id'],uuid4())
    await c.execute('UPDATE public.email_verification_jobs SET prepared_at=clock_timestamp() WHERE id=$1',mail['id'])
    with pytest.raises(asyncpg.CheckViolationError,match='immutable'):
        await c.execute('UPDATE public.email_verification_jobs SET payload_ciphertext=$2 WHERE id=$1',mail['id'],b'z'*4112)


@pytest.mark.asyncio
async def test_cleanup_preserves_an_unsent_change_notice_after_confirmation(installed):
    db,user,_=installed;c=db.connection
    req=await request(c,purpose='email_change',user_id=user,requested_role=None,credential_binding=b'b'*32)
    notice=await job(c,req,delivery_kind='email_changed_notice')
    await c.execute('UPDATE public.email_verification_requests SET consumed_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=$1',req['id'])
    async with service(db,'maintainer') as (_,role):
        await c.execute(f'SET ROLE {role}')
        try:
            with pytest.raises(asyncpg.CheckViolationError,match='notification'):
                await c.execute('DELETE FROM public.email_verification_requests WHERE id=$1',req['id'])
            with pytest.raises(asyncpg.CheckViolationError,match='Live'):
                await c.execute('DELETE FROM public.email_verification_jobs WHERE id=$1',notice['id'])
        finally:await c.execute('RESET ROLE')
    await c.execute("UPDATE public.email_verification_jobs SET state='discarded',completed_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=$1",notice['id'])
    async with service(db,'maintainer') as (_,role):
        await c.execute(f'SET ROLE {role}')
        try:await c.execute('DELETE FROM public.email_verification_requests WHERE id=$1',req['id'])
        finally:await c.execute('RESET ROLE')
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_jobs')==0


@pytest.mark.asyncio
async def test_discarded_dummy_delivery_can_be_purged_before_original_deadline(installed):
    db,_,_=installed;c=db.connection
    req=await request(c)
    mail=await job(c,req,request_id=None)
    await c.execute("UPDATE public.email_verification_jobs SET state='discarded',completed_at=clock_timestamp(),payload_ciphertext=NULL,payload_nonce=NULL,encryption_key_version=NULL WHERE id=$1",mail['id'])
    async with service(db,'maintainer') as (_,role):
        await c.execute(f'SET ROLE {role}')
        try:await c.execute('DELETE FROM public.email_verification_jobs WHERE id=$1',mail['id'])
        finally:await c.execute('RESET ROLE')
    assert await c.fetchval('SELECT count(*) FROM public.email_verification_jobs')==0
