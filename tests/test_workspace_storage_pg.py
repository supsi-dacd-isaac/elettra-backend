"""Optional workspace schema, real restricted roles and original-data preservation."""
from contextlib import asynccontextmanager
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import select, insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.workspace_definitions import WORKSPACE_TABLE_NAMES, CHECKS, GUARDS
from app.core.workspace_storage import validate_workspace_storage
from app.core.supervision_schema import validate_supervision_schema, validate_supervision_storage
from app.models import PersonalWorkspaces, WorkspaceResourceLinks
from test_supervision_schema_pg import database, seed_owner, RECOVERY_MIGRATION, ROOT
from test_workspace_preflight_pg import seed, assess
from test_support.database_preservation import database_snapshot

MIGRATION=ROOT/'db/migrations/019_personal_workspaces.sql'


async def migrate(c):
    try:await c.execute(MIGRATION.read_text())
    except BaseException:
        if c.is_in_transaction():await c.execute('ROLLBACK')
        raise


@pytest_asyncio.fixture
async def installed(database):
    c=database.connection
    await c.execute(RECOVERY_MIGRATION.read_text())
    await c.execute((ROOT/'db/migrations/018_email_verification.sql').read_text())
    await migrate(c)
    return database


async def workspace(c,user,agency):
    return await c.fetchval('INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2) RETURNING id',user,agency)


async def link(c,ws,owner,kind,id):
    assert kind in {'model','bus','depot','shift','prediction','optimization','analysis','revision','auxiliary_trip','private_stop'}
    return await c.execute(f'INSERT INTO public.workspace_resource_links(workspace_id,owner_user_id,resource_kind,resource_id,{kind}_id) VALUES($1,$2,$3,$4,$4)',ws,owner,kind,id)


@asynccontextmanager
async def service(db,principal):
    c=db.connection;role='workspace_storage_test_'+principal
    await c.execute(f"DROP ROLE IF EXISTS {role}; CREATE ROLE {role} LOGIN PASSWORD 'workspace-local-only'; GRANT elettra_workspace_{principal} TO {role}")
    url=make_url(os.environ['SUPERVISION_TEST_DATABASE_URL']).set(drivername='postgresql+asyncpg',username=role,password='workspace-local-only')
    engine=create_async_engine(url,poolclass=NullPool)
    try:yield async_sessionmaker(engine,expire_on_commit=False),role
    finally:await engine.dispose()


@pytest.mark.asyncio
async def test_check_expressions_match_pinned_postgresql_meaning(installed):
    checks={r['conname']:r['expression'] for r in await installed.connection.fetch("SELECT conname,pg_get_expr(conbin,conrelid) expression FROM pg_constraint WHERE contype='c' AND conrelid=ANY($1::regclass[])",['public.'+t for t in WORKSPACE_TABLE_NAMES])}
    assert checks==CHECKS,repr(checks)


@pytest.mark.asyncio
async def test_absent_workspace_storage_remains_optional(database):
    async with database.admin_sessions() as session:
        await validate_supervision_storage(session)
        with pytest.raises(RuntimeError,match='019_personal_workspaces'):
            await validate_workspace_storage(session,principal=None)


@pytest.mark.asyncio
async def test_expansion_preserves_all_original_values_and_does_not_populate_workspace_data(database):
    c=database.connection
    await seed(c)
    await c.execute(RECOVERY_MIGRATION.read_text())
    await c.execute((ROOT/'db/migrations/018_email_verification.sql').read_text())
    before=await database_snapshot(c)
    await migrate(c)
    after=await database_snapshot(c)
    assert set(after['tables'])==set(before['tables'])|{'public.'+t for t in WORKSPACE_TABLE_NAMES}
    for table in before['tables']:assert before['tables'][table]==after['tables'][table],table
    assert before['sequences']==after['sequences']
    assert before['large_object_metadata']==after['large_object_metadata']
    assert before['large_object_pages']==after['large_object_pages']
    assert [row for row in after['foreign_keys'] if row['name'] not in WORKSPACE_TABLE_NAMES]==before['foreign_keys']
    for table in WORKSPACE_TABLE_NAMES:
        assert after['tables']['public.'+table]['rows']==(1 if table=='workspace_schema_state' else 0)
    async with database.admin_sessions() as session:await validate_workspace_storage(session,principal=None)


@pytest.mark.asyncio
async def test_two_owners_same_agency_and_one_owner_multiple_agencies(installed):
    c=installed.connection;a,u=await seed_owner(c);b,v=await seed_owner(c)
    one=await workspace(c,u,a);two=await workspace(c,v,a);three=await workspace(c,u,b)
    assert len({one,two,three})==3
    with pytest.raises(asyncpg.UniqueViolationError):await workspace(c,u,a)
    await c.execute('INSERT INTO public.personal_workspace_preferences(user_id,workspace_id) VALUES($1,$2)',u,one)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await c.execute('UPDATE public.personal_workspace_preferences SET workspace_id=$2 WHERE user_id=$1',u,two)
    await c.execute('UPDATE public.personal_workspace_preferences SET workspace_id=$2 WHERE user_id=$1',u,three)
    assert await c.fetchval('SELECT company_id FROM public.users WHERE id=$1',u)==a


@pytest.mark.asyncio
async def test_supervisors_and_mutable_workspace_identity_are_rejected(installed):
    c=installed.connection;a,u=await seed_owner(c)
    await c.execute("UPDATE public.users SET role='supervisor',company_id=NULL WHERE id=$1",u)
    with pytest.raises(asyncpg.CheckViolationError):await workspace(c,u,a)
    await c.execute("UPDATE public.users SET role='analyst',company_id=$2 WHERE id=$1",u,a)
    ws=await workspace(c,u,a)
    with pytest.raises(asyncpg.CheckViolationError):await c.execute('UPDATE public.personal_workspaces SET agency_id=$2 WHERE id=$1',ws,a)
    with pytest.raises(asyncpg.CheckViolationError):await c.execute("UPDATE public.workspace_schema_state SET phase='active'")


@pytest.mark.asyncio
async def test_typed_links_reject_foreign_owner_missing_resource_and_wrong_kind(installed):
    c=installed.connection;a,u,model,*_=await seed(c);_,v=await seed_owner(c)
    ws=await workspace(c,u,a);other=await workspace(c,v,a)
    with pytest.raises(asyncpg.CheckViolationError):await link(c,other,v,'model',model)
    with pytest.raises(asyncpg.ForeignKeyViolationError):await link(c,ws,u,'model',uuid4())
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute("INSERT INTO public.workspace_resource_links(workspace_id,owner_user_id,resource_kind,resource_id,model_id) VALUES($1,$2,'bus',$3,$3)",ws,u,model)
    await link(c,ws,u,'model',model)
    with pytest.raises(asyncpg.CheckViolationError):await c.execute('UPDATE public.workspace_resource_links SET workspace_id=$1',ws)


@pytest.mark.asyncio
async def test_parent_links_are_consistent_independently_of_insert_order(installed):
    c=installed.connection;a,u,model,bus,*_=await seed(c);b,_=await seed_owner(c)
    first,second=await workspace(c,u,a),await workspace(c,u,b)
    with pytest.raises(asyncpg.CheckViolationError):
        async with c.transaction():
            await link(c,first,u,'bus',bus)
            await link(c,second,u,'model',model)
    assert not await c.fetchval('SELECT count(*) FROM public.workspace_resource_links')
    async with c.transaction():
        await link(c,first,u,'bus',bus)
        await link(c,first,u,'model',model)


@pytest.mark.asyncio
@pytest.mark.parametrize('principal',['api','mapper'])
async def test_effective_restricted_role_profiles_and_orm(installed,principal):
    c=installed.connection;a,u=await seed_owner(c)
    async with service(installed,principal) as (sessions,role):
        async with sessions() as session:
            await validate_workspace_storage(session,principal=principal)
            assert list(await session.scalars(select(PersonalWorkspaces)))==[]
            await session.execute(insert(PersonalWorkspaces).values(owner_user_id=u,agency_id=a))
            await session.commit()
        if principal=='api':
            await c.execute('SET ROLE '+role)
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):await link(c,uuid4(),u,'model',uuid4())
                with pytest.raises(asyncpg.InsufficientPrivilegeError):await c.execute('SELECT email,password_hash FROM public.users')
            finally:await c.execute('RESET ROLE')


@pytest.mark.asyncio
async def test_reapplication_and_resource_deletion_preserve_accounts_and_business(installed):
    c=installed.connection;a,u,model,bus,*_=await seed(c);ws=await workspace(c,u,a)
    await link(c,ws,u,'model',model)
    before=await database_snapshot(c)
    await migrate(c)
    after=await database_snapshot(c)
    assert before==after
    await c.execute('DELETE FROM public.buses WHERE id=$1',bus)
    await c.execute('DELETE FROM public.prediction_runs WHERE bus_model_id=$1',model)
    await c.execute('DELETE FROM public.buses_models WHERE id=$1',model)
    assert not await c.fetchval('SELECT count(*) FROM public.workspace_resource_links')
    assert await c.fetchval('SELECT id FROM public.users WHERE id=$1',u)==u
    assert await c.fetchval('SELECT id FROM public.personal_workspaces WHERE id=$1',ws)==ws


@pytest.mark.asyncio
async def test_partial_or_weakened_expansion_fails_disabled_readiness(installed):
    c=installed.connection
    await c.execute('DROP TABLE public.personal_workspace_preferences')
    async with installed.admin_sessions() as session:
        with pytest.raises(RuntimeError,match='workspace'):
            await validate_supervision_storage(session)
    with pytest.raises(asyncpg.RaiseError):await migrate(c)


@pytest.mark.asyncio
async def test_concurrent_workspace_creation_has_one_winner(installed):
    c=installed.connection;a,u=await seed_owner(c)
    async def create():
        other=await asyncpg.connect(os.environ['SUPERVISION_TEST_DATABASE_URL'])
        try:return await workspace(other,u,a)
        except asyncpg.UniqueViolationError:return None
        finally:await other.close()
    results=await asyncio.gather(create(),create())
    assert sum(value is not None for value in results)==1


@pytest.mark.asyncio
async def test_concurrent_neighbour_mapping_never_commits_mixed_workspaces(installed):
    c=installed.connection;a,u,model,bus,*_=await seed(c);b,_=await seed_owner(c)
    first,second=await workspace(c,u,a),await workspace(c,u,b)
    async def assign(ws,kind,id):
        other=await asyncpg.connect(os.environ['SUPERVISION_TEST_DATABASE_URL'])
        try:
            await link(other,ws,u,kind,id)
            return True
        except asyncpg.CheckViolationError:return False
        finally:await other.close()
    assert sum(await asyncio.gather(assign(first,'model',model),assign(second,'bus',bus)))==1
    assert await c.fetchval('SELECT count(*) FROM public.workspace_resource_links')==1


@pytest.mark.asyncio
async def test_mapping_refuses_stale_snapshot_isolation(installed):
    c=installed.connection;a,u,model,*_=await seed(c);ws=await workspace(c,u,a)
    for isolation in ['repeatable_read','serializable']:
        with pytest.raises(asyncpg.CheckViolationError):
            async with c.transaction(isolation=isolation):await link(c,ws,u,'model',model)


@pytest.mark.asyncio
@pytest.mark.parametrize('change',[
    'ALTER TABLE public.workspace_resource_links DISABLE TRIGGER workspace_resource_links_guard',
    'ALTER FUNCTION public.guard_personal_workspace() SECURITY DEFINER',
    'ALTER TABLE public.personal_workspace_preferences ENABLE ROW LEVEL SECURITY',
    'ALTER TABLE public.workspace_resource_links DROP CONSTRAINT workspace_resource_links_identity_check',
    'ALTER TABLE public.workspace_resource_links DROP CONSTRAINT workspace_resource_links_identity_check; ALTER TABLE public.workspace_resource_links ADD CONSTRAINT workspace_resource_links_identity_check CHECK(true)',
])
async def test_disabled_feature_rejects_schema_guard_or_security_drift(installed,change):
    await installed.connection.execute(change)
    async with installed.admin_sessions() as session:
        with pytest.raises(RuntimeError,match='workspace'):await validate_supervision_storage(session)


@pytest.mark.asyncio
async def test_mapper_cannot_inherit_credential_access_and_api_cannot_gain_mapping_writes(installed):
    c=installed.connection
    await c.execute('GRANT SELECT(email) ON public.users TO elettra_workspace_mapper')
    try:
        async with installed.admin_sessions() as session:
            with pytest.raises(RuntimeError,match='workspace'):await validate_supervision_storage(session)
    finally:await c.execute('REVOKE SELECT(email) ON public.users FROM elettra_workspace_mapper')
    await c.execute('GRANT INSERT ON public.workspace_resource_links TO elettra_workspace_api')
    async with installed.admin_sessions() as session:
        with pytest.raises(RuntimeError,match='workspace'):await validate_supervision_storage(session)


@pytest.mark.asyncio
async def test_recorded_agency_and_safe_second_company_deletion(installed):
    c=installed.connection;a,u,model,bus,shift,analysis,opt,pred=await seed(c);b,_=await seed_owner(c)
    ws=await workspace(c,u,b)
    snapshot=await c.fetchval("INSERT INTO public.prediction_runs(user_id,shift_id,bus_model_id,model_name,external_temp_celsius,agency_id_at_creation,agency_name_at_creation) VALUES($1,$2,$3,'synthetic',12,$4,'Original') RETURNING id",u,shift,model,a)
    with pytest.raises(asyncpg.CheckViolationError):await link(c,ws,u,'prediction',snapshot)
    with pytest.raises((asyncpg.RestrictViolationError,asyncpg.ForeignKeyViolationError)) as failure:
        await c.execute('DELETE FROM public.gtfs_agencies WHERE id=$1',b)
    assert failure.value.constraint_name=='personal_workspaces_agency_fkey'
    assert await c.fetchval('SELECT company_id FROM public.users WHERE id=$1',u)==a


@pytest.mark.asyncio
async def test_missing_prerequisites_and_nonfinite_clocks_never_install_partial_storage(database):
    c=database.connection;before=await database_snapshot(c)
    with pytest.raises(asyncpg.RaiseError):await migrate(c)
    assert before==await database_snapshot(c)
    await c.execute(RECOVERY_MIGRATION.read_text())
    await c.execute((ROOT/'db/migrations/018_email_verification.sql').read_text())
    await migrate(c);a,u=await seed_owner(c)
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute("INSERT INTO public.personal_workspaces(owner_user_id,agency_id,created_at) VALUES($1,$2,'infinity')",u,a)


@pytest.mark.asyncio
async def test_restricted_mapper_can_link_but_cannot_change_business_or_credentials(installed):
    c=installed.connection;a,u,model,*_=await seed(c);ws=await workspace(c,u,a)
    async with service(installed,'mapper') as (sessions,role):
        await c.execute('SET ROLE '+role)
        try:
            await link(c,ws,u,'model',model)
            with pytest.raises(asyncpg.InsufficientPrivilegeError):await c.execute("UPDATE public.buses_models SET name='forbidden' WHERE id=$1",model)
            with pytest.raises(asyncpg.InsufficientPrivilegeError):await c.execute('SELECT password_hash FROM public.users')
            with pytest.raises(asyncpg.InsufficientPrivilegeError):await c.execute("UPDATE public.workspace_schema_state SET phase='expansion'")
        finally:await c.execute('RESET ROLE')


@pytest.mark.asyncio
async def test_official_gtfs_trips_and_stops_cannot_be_bound_as_private(installed):
    c=installed.connection;a,u=await seed_owner(c);ws=await workspace(c,u,a)
    route=await c.fetchval("INSERT INTO public.gtfs_routes(route_id,agency_id) VALUES('synthetic',$1) RETURNING id",a)
    calendar=await c.fetchval("INSERT INTO public.gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date) VALUES('synthetic',1,1,1,1,1,1,1,'2026-01-01','2026-12-31') RETURNING id")
    trip=await c.fetchval("INSERT INTO public.gtfs_trips(route_id,service_id,gtfs_service_id,trip_id,status) VALUES($1,$2,'synthetic','synthetic','gtfs') RETURNING id",route,calendar)
    stop=await c.fetchval("INSERT INTO public.gtfs_stops(stop_id) VALUES('synthetic') RETURNING id")
    await c.execute('INSERT INTO public.gtfs_stops_times(trip_id,stop_id,stop_sequence) VALUES($1,$2,1)',trip,stop)
    with pytest.raises(asyncpg.CheckViolationError):await link(c,ws,u,'auxiliary_trip',trip)
    with pytest.raises(asyncpg.CheckViolationError):await link(c,ws,u,'private_stop',stop)


@pytest.mark.asyncio
async def test_comment_newlines_cannot_hide_mapping_fences_from_catalog_validation(installed):
    body=GUARDS['guard_workspace_link']
    start=body.index('    -- Serialize')
    end=body.index('    SELECT agency_id',start)
    # This valid PL/pgSQL body comments out the isolation check and mapping
    # lock by moving newlines, while preserving a whitespace-stripped digest.
    altered=body[:start]+body[start:end].replace('\n',' ')+'\n'+body[end:]
    await installed.connection.execute('CREATE OR REPLACE FUNCTION public.guard_workspace_link() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $test$'+altered+'$test$')
    async with installed.admin_sessions() as session:
        with pytest.raises(RuntimeError,match='workspace_resource_links_guard'):
            await validate_supervision_storage(session)
