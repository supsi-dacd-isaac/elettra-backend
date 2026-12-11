"""Read-only restricted PostgreSQL assessment on the guarded disposable fixture."""
import json
from uuid import uuid4

import asyncpg
import pytest

from app.services.workspace_preflight import collect, PreflightIncomplete
from test_supervision_schema_pg import database, seed_owner
from test_support.database_preservation import database_snapshot, assert_database_preserved


async def seed(c):
    await c.execute('SET search_path=pg_catalog,public')
    agency,user=await seed_owner(c)
    model=await c.fetchval("INSERT INTO buses_models(name,user_id) VALUES('Synthetic model',$1) RETURNING id",user)
    bus=await c.fetchval("INSERT INTO buses(name,user_id,bus_model_id) VALUES('Synthetic bus',$1,$2) RETURNING id",user,model)
    shift=await c.fetchval("INSERT INTO shifts(name,bus_id) VALUES('Synthetic shift',$1) RETURNING id",bus)
    analysis=await c.fetchval("INSERT INTO yearly_analysis(name,features) VALUES('Synthetic analysis',$1::jsonb) RETURNING id",json.dumps({'_owner_user_id':str(user),'config':{'shift_ids':[str(shift)]}}))
    optimization=await c.fetchval("INSERT INTO optimization_runs(user_id,mode,input_params) VALUES($1,'battery_only',$2::jsonb) RETURNING id",user,json.dumps({'shift_ids':[str(shift)]}))
    await c.execute('UPDATE yearly_analysis SET optimization_run_id=$2 WHERE id=$1',analysis,optimization)
    prediction=await c.fetchval("INSERT INTO prediction_runs(user_id,shift_id,bus_model_id,yearly_analysis_id,model_name,external_temp_celsius) VALUES($1,$2,$3,$4,'synthetic',12) RETURNING id",user,shift,model,analysis)
    return agency,user,model,bus,shift,analysis,optimization,prediction


async def assess(c,**kwargs):
    async with c.transaction(isolation='repeatable_read',readonly=True):
        return await collect(c,**kwargs)


@pytest.mark.asyncio
async def test_preflight_preserves_all_original_rows_history_sequences_and_large_objects(database):
    c=database.connection
    await seed(c)
    before=await database_snapshot(c)
    first=await assess(c);second=await assess(c)
    assert first==second
    assert first[0]['counts']['prediction']['resolved']==1
    assert first[0]['counts']['analysis']['resolved']==1
    assert not first[0]['source_schema']['email_verification']
    assert_database_preserved(before,await database_snapshot(c))


@pytest.mark.asyncio
async def test_real_read_only_role_needs_no_user_email_or_password_access(database):
    c=database.connection;await seed(c)
    await c.execute('DROP ROLE IF EXISTS workspace_preflight_reader; CREATE ROLE workspace_preflight_reader NOLOGIN')
    tables=['gtfs_agencies','buses_models','buses','depots','shifts','prediction_runs','optimization_runs',
            'yearly_analysis','yearly_analysis_weather_revisions','gtfs_trips','gtfs_routes','gtfs_stops',
            'gtfs_stops_times','elevation_profile_jobs','shifts_structures','trip_predictions','supervision_agency_provenance']
    await c.execute('GRANT USAGE ON SCHEMA public TO workspace_preflight_reader')
    await c.execute('GRANT SELECT ON '+','.join('public.'+t for t in tables)+' TO workspace_preflight_reader')
    await c.execute('GRANT SELECT(id,company_id,role) ON public.users TO workspace_preflight_reader')
    await c.execute('SET ROLE workspace_preflight_reader')
    try:
        summary,_=await assess(c)
        assert summary['complete']
        with pytest.raises(asyncpg.InsufficientPrivilegeError):await c.fetch('SELECT email,password_hash FROM public.users')
        async with c.transaction(isolation='repeatable_read',readonly=True):
            with pytest.raises(asyncpg.ReadOnlySQLTransactionError):await c.execute('CREATE TABLE public.must_not_exist(id int)')
    finally:await c.execute('RESET ROLE')


@pytest.mark.asyncio
async def test_inconsistent_legacy_references_are_reported_without_fixing_them(database):
    c=database.connection;_,user,model,bus,shift,analysis,optimization,prediction=await seed(c)
    _,foreign=await seed_owner(c)
    await c.execute('UPDATE buses_models SET user_id=$2 WHERE id=$1',model,foreign)
    orphan=await c.fetchval("INSERT INTO yearly_analysis(name,features) VALUES('Unassigned','{}') RETURNING id")
    before=await database_snapshot(c)
    summary,private=await assess(c)
    rows={r['id']:r for r in private['resources']}
    assert rows[str(bus)]['classification']=='conflicting'
    assert rows[str(prediction)]['classification']=='conflicting'
    assert rows[str(orphan)]['classification']=='missing'
    assert all(str(id) not in json.dumps(summary) for id in [user,foreign,model,prediction])
    assert_database_preserved(before,await database_snapshot(c))


@pytest.mark.asyncio
async def test_busless_shift_derivation_does_not_claim_access_and_invalid_json_is_not_skipped(database):
    c=database.connection;_,_,_,_,shift,_,optimization,_=await seed(c)
    await c.execute('UPDATE shifts SET bus_id=NULL WHERE id=$1',shift)
    summary,private=await assess(c)
    row=next(r for r in private['resources'] if r['id']==str(shift))
    assert row['classification']=='resolved' and 'derived_owner_requires_policy' in row['reasons']
    assert not summary['migration_ready']
    await c.execute("UPDATE optimization_runs SET input_params='{\"shift_ids\":[\"private-invalid-canary\"]}' WHERE id=$1",optimization)
    summary,private=await assess(c)
    assert next(r for r in private['resources'] if r['id']==str(optimization))['classification']=='invalid'
    assert 'private-invalid-canary' not in json.dumps((summary,private))


@pytest.mark.asyncio
async def test_cursor_metadata_limits_and_oversized_references_fail_incomplete(database):
    c=database.connection;*_,optimization,prediction=await seed(c)
    with pytest.raises(PreflightIncomplete):await assess(c,max_rows=1)
    await c.execute('UPDATE optimization_runs SET input_params=$2::jsonb WHERE id=$1',optimization,json.dumps({'shift_ids':['x'*70_000]}))
    with pytest.raises(PreflightIncomplete):await assess(c)


@pytest.mark.asyncio
async def test_missing_storage_and_rls_cannot_be_reported_as_complete(database):
    c=database.connection
    await c.execute('ALTER TABLE public.buses_models ENABLE ROW LEVEL SECURITY')
    with pytest.raises(PreflightIncomplete):await assess(c)
    await c.execute('ALTER TABLE public.buses_models DISABLE ROW LEVEL SECURITY')
    await c.execute('DROP TABLE public.yearly_analysis_weather_revisions')
    with pytest.raises(PreflightIncomplete):await assess(c)


@pytest.mark.asyncio
async def test_writable_or_inconsistent_transaction_is_rejected(database):
    c=database.connection
    with pytest.raises(PreflightIncomplete):await collect(c)
    async with c.transaction():
        with pytest.raises(PreflightIncomplete):await collect(c)
    async with c.transaction(readonly=True):
        with pytest.raises(PreflightIncomplete):await collect(c)


@pytest.mark.asyncio
async def test_auxiliary_trips_stops_and_history_are_inventoried_without_shared_gtfs_duplication(database):
    c=database.connection;agency,user,model,bus,shift,analysis,optimization,prediction=await seed(c)
    route=await c.fetchval("INSERT INTO public.gtfs_routes(route_id,agency_id) VALUES('synthetic',$1) RETURNING id",agency)
    calendar=await c.fetchval("INSERT INTO public.gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date) VALUES('synthetic',1,1,1,1,1,1,1,'2026-01-01','2026-12-31') RETURNING id")
    async def trip(status):
        return await c.fetchval('INSERT INTO public.gtfs_trips(route_id,service_id,gtfs_service_id,trip_id,status) VALUES($1,$2,\'synthetic\',$3,$4::public.trip_status) RETURNING id',route,calendar,str(uuid4()),status)
    private,shared=await trip('depot'),await trip('gtfs')
    stop=await c.fetchval("INSERT INTO public.gtfs_stops(stop_id) VALUES('synthetic-stop') RETURNING id")
    await c.execute("INSERT INTO public.depots(user_id,name,stop_id) VALUES($1,'Synthetic depot',$2)",user,stop)
    for id in [private,shared]:await c.execute('INSERT INTO public.shifts_structures(trip_id,shift_id,sequence_number) VALUES($1,$2,1)',id,shift)
    await c.execute('INSERT INTO public.elevation_profile_jobs(trip_id,payload,output_object_name) VALUES($1,$2::jsonb,\'synthetic-object\')',private,json.dumps({'owner_user_id':str(user)}))
    await c.execute('INSERT INTO public.gtfs_stops_times(trip_id,stop_id,stop_sequence) VALUES($1,$2,1)',private,stop)
    await c.execute("INSERT INTO public.supervision_agency_provenance(resource_kind,resource_id,owner_user_id,agency_id,agency_name,operation_id) VALUES('prediction',$1,$2,$3,'Synthetic',$4)",prediction,user,agency,uuid4())
    summary,private_report=await assess(c)
    assert summary['counts']['auxiliary_trip']['resolved']==1
    assert summary['counts']['private_stop']['resolved']==1
    assert str(shared) not in {r['id'] for r in private_report['resources']}
    await c.execute('INSERT INTO public.gtfs_stops_times(trip_id,stop_id,stop_sequence) VALUES($1,$2,1)',shared,stop)
    assert (await assess(c))[0]['counts']['private_stop']['resolved']==0


@pytest.mark.asyncio
async def test_cli_connection_uses_read_only_snapshot_and_prints_only_summary(database,monkeypatch,capsys):
    import os
    from types import SimpleNamespace
    from scripts.workspace_preflight import run
    await seed(database.connection)
    before=await database_snapshot(database.connection)
    monkeypatch.setenv('WORKSPACE_PREFLIGHT_DATABASE_URL',os.environ['SUPERVISION_TEST_DATABASE_URL'])
    result=await run(SimpleNamespace(timeout_seconds=30,statement_seconds=5,max_resources=1000,max_rows=10000,private_report=None))
    assert result==0
    summary=json.loads(capsys.readouterr().out)
    assert summary['complete'] and 'resources' not in summary
    assert_database_preserved(before,await database_snapshot(database.connection))
