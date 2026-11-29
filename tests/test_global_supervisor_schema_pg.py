"""Global identity expansion: guarded disposable PostgreSQL, never a live DB."""
import json
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio

from test_support.database_preservation import database_snapshot, assert_database_preserved
from test_supervision_schema_pg import (
    database, seed_owner, preflight, event, ROOT, INIT, MARKER,
    MIGRATION, OPERATION_MIGRATION, HISTORY_MIGRATION, GLOBAL_MIGRATION, RUNTIME, MAINTENANCE,
)

FINAL = ROOT/'ops/enforce_global_supervisors.sql'
ACK = "SET elettra.global_supervisors_ack='enforce-global-supervisors';\n"


@pytest_asyncio.fixture
async def legacy(database):
    c=database.connection
    await c.execute('DROP SCHEMA public CASCADE; CREATE SCHEMA public')
    await c.execute(INIT.read_text().split(MARKER)[0])
    for path in (MIGRATION,OPERATION_MIGRATION,HISTORY_MIGRATION):await c.execute(path.read_text())
    agency,user=await seed_owner(c)
    await c.execute("UPDATE public.supervision_state SET activated_at=clock_timestamp(),activity_history_from=clock_timestamp()-interval '10 days'")
    sid=await c.fetchval("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,expires_at) VALUES($1,$2,'Original agency',clock_timestamp()+interval '1 day') RETURNING id",user,agency)
    await event(c,owner_user_id=user,resource_agency_id=agency,resource_agency_name='Original agency')
    await c.execute("INSERT INTO public.optimization_runs(user_id,mode,input_params,results,status) VALUES($1,'battery_only',$2,$3,'completed')",user,
                    json.dumps({'legacy':True,'unknown':{'references':['missing-id',None]},'energy':123.456}),json.dumps({'saved':[1,2,3],'unicode':'Lugano – storico'}))
    await c.execute("INSERT INTO public.yearly_analysis(name,features) VALUES('Legacy annual',$1)",json.dumps({'_owner_user_id':str(user),'results':{'energy':42},'unknown_field':[None,True]}))
    # Unknown/custom tables, sequences, duplicate keyless rows, bytea, arrays and
    # large objects are deliberately outside the ORM's application table list.
    await c.execute('CREATE SCHEMA preservation_extra; CREATE TABLE preservation_extra.payloads(id bigserial PRIMARY KEY,owner_id uuid REFERENCES public.users(id),raw bytea,labels text[],amount numeric(30,10),payload jsonb); CREATE TABLE preservation_extra.keyless(payload text)')
    await c.execute("INSERT INTO preservation_extra.payloads(owner_id,raw,labels,amount,payload) VALUES($1,$2,$3,123456789012345.1234567890,$4)",user,b'\x00\xff\x01',['α',None,'legacy'],json.dumps({'raw':'unchanged','nested':[1,None]}))
    await c.execute("INSERT INTO preservation_extra.keyless VALUES ('b'),('a'),('a'),(NULL); SELECT lo_from_bytea(0,decode('00ff01','hex'))")
    try:yield database,agency,user,sid
    finally:
        await c.execute('ROLLBACK') if c.is_in_transaction() else None
        await c.execute('DROP SCHEMA IF EXISTS preservation_extra CASCADE')
        await c.execute('SELECT lo_unlink(oid) FROM pg_largeobject_metadata')


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['analyst','supervisor'])
async def test_expansion_preserves_every_original_typed_row_and_relation(legacy,role):
    db,agency,user,sid=legacy;c=db.connection
    await c.execute('UPDATE public.users SET role=$1 WHERE id=$2',role,user)
    async with c.transaction(isolation='repeatable_read',readonly=True):before=await database_snapshot(c)
    await c.execute(GLOBAL_MIGRATION.read_text())
    async with c.transaction(isolation='repeatable_read',readonly=True):after=await database_snapshot(c,projection=before)
    assert_database_preserved(before,after,new_empty_tables=['public.supervision_agency_provenance'])
    assert await c.fetchval('SELECT company_id FROM public.users WHERE id=$1',user)==agency
    assert await c.fetchval('SELECT role_at_login FROM public.auth_sessions WHERE id=$1',sid) is None
    full_after=await database_snapshot(c)
    await c.execute(GLOBAL_MIGRATION.read_text())
    assert_database_preserved(full_after,await database_snapshot(c))
    await preflight(db)


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['admin','analyst','viewer'])
async def test_ordinary_users_still_require_a_valid_agency(database,role):
    with pytest.raises(asyncpg.CheckViolationError):
        await database.connection.execute("INSERT INTO public.users(email,full_name,password_hash,role) VALUES($1,'No agency','hash',$2)",str(uuid4())+'@example.invalid',role)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await database.connection.execute("INSERT INTO public.users(company_id,email,full_name,password_hash,role) VALUES($1,$2,'Invalid agency','hash',$3)",uuid4(),str(uuid4())+'@example.invalid',role)


@pytest.mark.asyncio
@pytest.mark.parametrize('role,with_agency,valid',[(None,True,True),(None,False,False),('supervisor',False,True),('supervisor',True,False),('analyst',True,True),('admin',False,False),('unexpected',True,False)])
async def test_session_context_distinguishes_legacy_global_and_ordinary(database,role,with_agency,valid):
    c=database.connection
    sql="INSERT INTO public.auth_sessions(user_id,role_at_login,agency_id_at_login,agency_name_at_login,expires_at) VALUES($1,$2,$3,$4,clock_timestamp()+interval '1 hour')"
    args=(uuid4(),role,uuid4() if with_agency else None,'Agency' if with_agency else None)
    if valid:await c.execute(sql,*args)
    else:
        with pytest.raises(asyncpg.CheckViolationError):await c.execute(sql,*args)


@pytest.mark.asyncio
async def test_new_login_role_is_immutable_even_for_owner(database):
    c=database.connection
    sid=await c.fetchval("INSERT INTO public.auth_sessions(user_id,role_at_login,expires_at) VALUES($1,'supervisor',clock_timestamp()+interval '1 hour') RETURNING id",uuid4())
    with pytest.raises(asyncpg.CheckViolationError):await c.execute('UPDATE public.auth_sessions SET role_at_login=NULL WHERE id=$1',sid)
    await c.execute("UPDATE public.auth_sessions SET ended_at=clock_timestamp(),end_reason='logout' WHERE id=$1",sid)


async def provenance(c):
    return await c.fetchrow("INSERT INTO public.supervision_agency_provenance(resource_kind,resource_id,owner_user_id,agency_id,agency_name,operation_id) VALUES('prediction',$1,$2,$3,'Former agency',$4) RETURNING *",uuid4(),uuid4(),uuid4(),uuid4())


@pytest.mark.asyncio
async def test_provenance_is_operator_only_immutable_and_independent_of_retention(database):
    c=database.connection;row=await provenance(c)
    for role in (RUNTIME,MAINTENANCE):
        await c.execute(f'SET ROLE {role}')
        try:
            assert await c.fetchval('SELECT count(*) FROM public.supervision_agency_provenance')==1
            with pytest.raises(asyncpg.InsufficientPrivilegeError):await provenance(c)
            for statement in ("UPDATE public.supervision_agency_provenance SET agency_name='changed'",'DELETE FROM public.supervision_agency_provenance','TRUNCATE public.supervision_agency_provenance'):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):await c.execute(statement)
        finally:await c.execute('RESET ROLE')
    for statement in ("UPDATE public.supervision_agency_provenance SET agency_name='changed'",'DELETE FROM public.supervision_agency_provenance'):
        with pytest.raises(asyncpg.CheckViolationError,match='immutable'):await c.execute(statement)
    await c.execute('DELETE FROM public.audit_events; DELETE FROM public.auth_sessions')
    assert await c.fetchrow('SELECT * FROM public.supervision_agency_provenance')==row


@pytest.mark.asyncio
@pytest.mark.parametrize('damage,expected',[
    ('ALTER TABLE public.users DROP CONSTRAINT users_agency_check','users_agency_check'),
    ('ALTER TABLE public.users DROP CONSTRAINT users_gtfs_agencies_id_fkey','users_gtfs_agencies_id_fkey'),
    ('ALTER TABLE public.auth_sessions DROP CONSTRAINT auth_sessions_agency_context_check','agency_context_check'),
    ('ALTER TABLE public.auth_sessions DROP COLUMN role_at_login CASCADE','role_at_login'),
    ('DROP INDEX public.supervision_agency_provenance_owner_idx','provenance_owner_idx'),
    ('ALTER TABLE public.supervision_agency_provenance DISABLE TRIGGER agency_provenance_immutable','agency_provenance_immutable'),
    (f'GRANT INSERT ON public.supervision_agency_provenance TO {RUNTIME}','provenance_write'),
    (f'GRANT UPDATE(agency_name) ON public.supervision_agency_provenance TO {RUNTIME}','provenance_write'),
    ('ALTER TABLE public.users ADD CONSTRAINT users_global_supervisor_check CHECK (true)','users_global_supervisor_check'),
])
async def test_preflight_rejects_missing_or_unsafe_global_storage(database,damage,expected):
    await database.connection.execute(damage)
    with pytest.raises(RuntimeError,match=expected):await preflight(database)


async def final(c,ack=True):
    try:await c.execute((ACK if ack else '')+FINAL.read_text())
    finally:
        if c.is_in_transaction():await c.execute('ROLLBACK')


@pytest.mark.asyncio
async def test_final_constraint_is_explicit_and_refuses_unconverted_accounts_without_data_changes(database):
    c=database.connection;agency,user=await seed_owner(c)
    await c.execute("UPDATE public.users SET role='supervisor' WHERE id=$1",user)
    before=await database_snapshot(c)
    with pytest.raises(asyncpg.RaiseError,match='acknowledgement'):await final(c,False)
    with pytest.raises(asyncpg.CheckViolationError):await final(c)
    assert_database_preserved(before,await database_snapshot(c))
    assert await c.fetchval('SELECT company_id FROM public.users WHERE id=$1',user)==agency


@pytest.mark.asyncio
async def test_final_constraint_cannot_be_applied_by_runtime_and_enforces_global_only(database):
    c=database.connection;await c.execute(f'SET ROLE {RUNTIME}')
    try:
        with pytest.raises(asyncpg.RaiseError,match='migration owner'):await final(c)
    finally:await c.execute('RESET ROLE')
    await final(c);before=await database_snapshot(c);await final(c)
    assert_database_preserved(before,await database_snapshot(c));await preflight(database)
    agency,ordinary=await seed_owner(c)
    with pytest.raises(asyncpg.CheckViolationError):await c.execute("UPDATE public.users SET role='supervisor' WHERE id=$1",ordinary)
    await c.execute("UPDATE public.users SET role='supervisor',company_id=NULL WHERE id=$1",ordinary)
    assert await c.fetchval('SELECT role FROM public.users WHERE id=$1',ordinary)=='supervisor'


@pytest.mark.asyncio
async def test_final_constraint_refuses_the_old_schema_without_mutating_it(legacy):
    db,_,_,_=legacy;c=db.connection
    before=await database_snapshot(c)
    with pytest.raises(asyncpg.RaiseError,match='migration 016'):await final(c)
    assert_database_preserved(before,await database_snapshot(c))
