"""Real transactions and restricted grants, on the guarded disposable database."""

import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
import pytest_asyncio
from asyncpg.exceptions import CheckViolationError
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import (
    BusesModels, Buses, Depots, GtfsRoutes, GtfsTrips, GtfsStops, OptimizationRuns, PredictionRuns,
    Shifts, ShiftsStructures, YearlyAnalysis,
)
from app.services.simulation_recovery import reconcile_interrupted_simulation_jobs
from app.services.work_audit import WorkActor, WorkAuditAsyncSession, WorkAuditSession, bind_system_work
from test_supervision_schema_pg import database, seed_owner, RUNTIME  # noqa: F401


@pytest_asyncio.fixture
async def work(database, monkeypatch):
    c = database.connection
    agency, owner = await seed_owner(c)
    tables = await c.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename NOT IN ('audit_events','auth_sessions','supervision_state','supervision_agency_provenance')")
    for row in tables:
        await c.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON public.{row[0]} TO {RUNTIME}')
    metrics = SimpleNamespace(note_failure=Mock(), note_success=Mock())
    monkeypatch.setattr('app.services.security_audit.get_security_audit', lambda: metrics)
    factory = async_sessionmaker(database.sessions.kw['bind'], class_=WorkAuditAsyncSession,
                                 sync_session_class=WorkAuditSession, expire_on_commit=False)
    rid = uuid4()
    actor = WorkActor(owner, 'analyst', agency, 'Original agency', uuid4(), rid, rid)
    model, bus, shift = uuid4(), uuid4(), uuid4()
    await c.execute("INSERT INTO public.buses_models(id,user_id,name) VALUES($1,$2,'Seed model')", model, owner)
    await c.execute("INSERT INTO public.buses(id,user_id,bus_model_id,name) VALUES($1,$2,$3,'Seed bus')", bus, owner, model)
    await c.execute("INSERT INTO public.shifts(id,bus_id,name) VALUES($1,$2,'Seed shift')", shift, bus)
    yield SimpleNamespace(c=c, sessions=factory, actor=actor, agency=agency, owner=owner,
                          model=model, bus=bus, shift=shift, metrics=metrics)


def prediction(work, **kwargs):
    return PredictionRuns(user_id=work.owner, shift_id=work.shift, bus_model_id=work.model,
                          model_name='test-model', external_temp_celsius=20, status='pending', **kwargs)


def optimization(work, **kwargs):
    return OptimizationRuns(user_id=work.owner, mode='battery_only', input_params={}, status='pending', **kwargs)


async def events(work, action=None):
    rows = await work.c.fetch('SELECT * FROM public.audit_events ORDER BY recorded_at,id')
    return [dict(row, metadata=json.loads(row['metadata'])) for row in rows if action is None or row['action'] == action]


@pytest.mark.asyncio
async def test_work_crud_is_coalesced_across_flushes_and_survives_deletion(work):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        model = BusesModels(user_id=work.owner, name='Private name', specs={'secret': 'private specs'})
        db.add(model)
        await db.flush()
        model.description = 'private details'
        await db.commit()
        rows = await events(work)
        assert len(rows) == 1 and rows[0]['action'] == 'work.created'
        assert rows[0]['resource_type'] == 'bus_model'
        assert rows[0]['owner_user_id'] == work.owner
        assert rows[0]['resource_agency_id'] == work.agency
        assert rows[0]['session_id'] == work.actor.session_id
        assert 'description' in rows[0]['metadata']['changed_fields']
        assert 'private' not in json.dumps(rows[0]['metadata']).lower()
        model.name = 'Renamed'
        await db.commit()
        await db.delete(model)
        await db.commit()
    assert [e['action'] for e in await events(work)] == ['work.created', 'work.updated', 'work.deleted']
    assert not await work.c.fetchval('SELECT EXISTS(SELECT FROM public.buses_models WHERE id=$1)', model.id)


@pytest.mark.asyncio
async def test_rollback_and_nested_savepoints_do_not_publish_tentative_work(work):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        db.add(BusesModels(user_id=work.owner, name='Outer rollback'))
        await db.flush()
        await db.rollback()
        survivor = BusesModels(user_id=work.owner, name='Survivor')
        db.add(survivor)
        await db.flush()
        nested = await db.begin_nested()
        db.add(BusesModels(user_id=work.owner, name='Savepoint rollback'))
        await db.flush()
        await nested.rollback()
        async with db.begin_nested():
            db.add(BusesModels(user_id=work.owner, name='Savepoint committed'))
            await db.flush()
        assert await events(work) == []
        await db.commit()
    rows = await events(work)
    assert len(rows) == 2
    assert all(e['action'] == 'work.created' for e in rows)
    assert await work.c.fetchval("SELECT count(*) FROM public.buses_models WHERE name LIKE '%rollback%'") == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('run_job', [False, True])
async def test_audit_write_failure_rolls_back_work_and_submission(work, run_job):
    await work.c.execute('REVOKE INSERT ON public.audit_events FROM elettra_audit_writer')
    try:
        async with work.sessions() as db:
            db.info['work_actor'] = work.actor
            obj = optimization(work) if run_job else BusesModels(user_id=work.owner, name='Must roll back')
            db.add(obj)
            await db.flush()
            obj_id = obj.id
            with pytest.raises(HTTPException) as failure:
                await db.commit()
            assert failure.value.status_code == 503
            table = 'optimization_runs' if run_job else 'buses_models'
            assert not await work.c.fetchval(f'SELECT EXISTS(SELECT FROM public.{table} WHERE id=$1)', obj_id)
            assert await events(work) == []
            work.metrics.note_failure.assert_called_once()
    finally:
        await work.c.execute('GRANT INSERT ON public.audit_events TO elettra_audit_writer')


@pytest.mark.asyncio
async def test_audit_failure_rolls_back_a_worker_terminal_state(work):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        run = optimization(work)
        db.add(run)
        await db.commit()
        run.status = 'running'
        await db.commit()
    await work.c.execute('REVOKE INSERT ON public.audit_events FROM elettra_audit_writer')
    try:
        async with work.sessions() as worker:
            saved = await worker.get(OptimizationRuns, run.id)
            saved.status = 'completed'
            saved.results = {'private_result': 42}
            with pytest.raises(HTTPException) as failure:
                await worker.commit()
            assert failure.value.status_code == 503
        persisted = await work.c.fetchrow('SELECT status,completed_at,results FROM public.optimization_runs WHERE id=$1', run.id)
        assert persisted['status'] == 'running'
        assert persisted['completed_at'] is persisted['results'] is None
        assert not await events(work, 'simulation.completed')
    finally:
        await work.c.execute('GRANT INSERT ON public.audit_events TO elettra_audit_writer')


@pytest.mark.asyncio
async def test_batch_submission_is_bounded_and_links_every_physical_run(work):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        for _ in range(100):
            db.add(prediction(work))
            await db.flush()  # The real endpoint allocates IDs one at a time.
        await db.commit()
    rows = await events(work)
    assert len(rows) == 1 and rows[0]['action'] == 'simulation.submitted'
    assert rows[0]['metadata']['run_count'] == 100
    assert len(rows[0]['metadata']['runs']) == 64
    assert len(json.dumps(rows[0]['metadata']).encode()) < 8192
    assert await work.c.fetchval('SELECT count(*) FROM public.prediction_runs WHERE audit_operation_id=$1', work.actor.operation_id) == 100
    assert await work.c.fetchval('SELECT count(*) FROM public.prediction_runs WHERE agency_id_at_creation=$1', work.agency) == 100


@pytest.mark.asyncio
@pytest.mark.parametrize('terminal', ['completed', 'failed'])
async def test_worker_lifecycle_has_durable_operation_system_actor_and_timestamps(work, terminal):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        runs = [prediction(work), optimization(work), optimization(work)]
        db.add_all(runs)
        await db.commit()
        ids = [(type(run), run.id) for run in runs]
    async with work.sessions() as worker:
        for cls, rid in ids:
            run = await worker.get(cls, rid)
            run.status = 'running'
        await worker.commit()
        for cls, rid in ids:
            run = await worker.get(cls, rid)
            assert run.started_at is not None
            run.status = terminal
            if cls is OptimizationRuns:
                run.results = {'error': 'private exception /secret/path API-key'}
        await worker.commit()
        await worker.commit()  # Retrying an already persisted outcome is inert.
    rows = await events(work)
    assert len(rows) == 7
    for row in rows[1:]:
        assert row['actor_kind'] == 'system'
        assert row['actor_user_id'] is row['actor_role'] is row['session_id'] is None
        assert row['owner_user_id'] == work.owner
        assert row['resource_agency_id'] == work.agency
        assert row['operation_id'] == work.actor.operation_id
        assert 'private' not in json.dumps(row['metadata'])
        if terminal == 'failed' and row['action'] == 'simulation.failed':
            assert row['reason_code'] == 'calculation_failed'
    for cls, rid in ids:
        async with work.sessions() as db:
            run = await db.get(cls, rid)
            assert run.completed_at >= run.started_at
            run.status = 'running'
            with pytest.raises(ValueError, match='terminal'):
                await db.commit()
            await db.rollback()


@pytest.mark.asyncio
async def test_recovery_closes_pending_running_once_and_preserves_legacy_unknown(work):
    legacy = await work.c.fetchval("INSERT INTO public.optimization_runs(user_id,mode,input_params,status) VALUES($1,'battery_only','{}','running') RETURNING id", work.owner)
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        pending = prediction(work)
        db.add(pending)
        await db.commit()
    async with work.sessions() as db:
        assert await reconcile_interrupted_simulation_jobs(db) == (1, 1)
        assert await reconcile_interrupted_simulation_jobs(db) == (0, 0)
    failed = await events(work, 'simulation.failed')
    assert len(failed) == 2
    assert all(e['actor_kind'] == 'system' and e['reason_code'] == 'api_restart' for e in failed)
    old = next(e for e in failed if e['resource_id'] == legacy)
    assert old['owner_user_id'] == work.owner
    assert old['resource_agency_id'] is old['resource_agency_name'] is old['operation_id'] is None
    assert await work.c.fetchval('SELECT started_at FROM public.prediction_runs WHERE id=$1', pending.id) is None


@pytest.mark.asyncio
async def test_new_analysis_inherits_recorded_source_agency_and_worker_children_link_parent(work):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        source = optimization(work)
        db.add(source)
        await db.commit()
    await work.c.execute("UPDATE public.gtfs_agencies SET agency_name='Renamed agency' WHERE id=$1", work.agency)
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        analysis = YearlyAnalysis(name='Annual', optimization_run_id=source.id,
                                  features={'_owner_user_id': str(work.owner)})
        db.add(analysis)
        await db.commit()
        assert analysis.agency_name_at_creation == 'Original agency'
    async with work.sessions() as worker:
        parent = await worker.get(OptimizationRuns, source.id)
        worker.info['audit_parent_run'] = parent
        child = prediction(work)
        worker.add(child)
        await worker.commit()
        assert child.audit_operation_id == source.audit_operation_id
        assert child.agency_name_at_creation == 'Original agency'
    assert len(await events(work, 'simulation.submitted')) == 1


@pytest.mark.asyncio
async def test_depot_coordinate_only_changes_are_audited_as_logical_parent(work):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        stop = GtfsStops(stop_id=f'depot_{uuid4()}', stop_name='Depot', stop_lat=46, stop_lon=8)
        db.add(stop)
        await db.flush()
        depot = Depots(user_id=work.owner, name='Depot', stop_id=stop.id)
        db.add(depot)
        await db.commit()
        stop.stop_lat = 47
        await db.commit()
    rows = await events(work)
    assert [r['resource_type'] for r in rows] == ['depot', 'depot']
    assert [r['action'] for r in rows] == ['work.created', 'work.updated']
    assert rows[1]['metadata'] == {'changed_fields': ['location']}


@pytest.mark.asyncio
async def test_shared_gtfs_auxiliary_and_child_only_block_edits_have_verified_context(work):
    calendar = await work.c.fetchval("""
        INSERT INTO public.gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date)
        VALUES('auxiliary',1,1,1,1,1,1,1,DATE '2026-01-01',DATE '2026-12-31') RETURNING id
    """)
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        route = GtfsRoutes(route_id=str(uuid4()), agency_id=work.agency)
        db.add(route)
        await db.flush()
        shared = GtfsTrips(route_id=route.id, service_id=calendar, gtfs_service_id='auxiliary', trip_id=str(uuid4()), status='gtfs')
        auxiliary = GtfsTrips(route_id=route.id, service_id=calendar, gtfs_service_id='auxiliary', trip_id=str(uuid4()), status='transfer')
        # A client-chosen stop ID must never suppress shared GTFS history.
        stop = GtfsStops(stop_id=f'depot_{uuid4()}', stop_name='Explicit shared stop')
        db.add_all([shared, auxiliary, stop])
        await db.commit()
        db.add(ShiftsStructures(shift_id=work.shift, trip_id=shared.id, sequence_number=1))
        await db.commit()
    rows = await events(work)
    assert {e['resource_type'] for e in rows} == {'gtfs_route', 'gtfs_trip', 'auxiliary_trip', 'gtfs_stop', 'shift'}
    assert all(e['resource_agency_id'] == work.agency for e in rows)
    assert all(e['owner_user_id'] is None for e in rows if e['resource_type'].startswith('gtfs_'))
    assert next(e for e in rows if e['resource_type'] == 'auxiliary_trip')['owner_user_id'] == work.owner
    child = next(e for e in rows if e['resource_type'] == 'shift')
    assert child['metadata'] == {'changed_fields': ['structures']}
    assert child['owner_user_id'] == work.owner


@pytest.mark.asyncio
async def test_cascaded_prediction_deletion_retains_the_run_and_operation_in_history(work):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        run = prediction(work)
        db.add(run)
        await db.commit()
        rid = run.id
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        await db.delete(await db.get(Shifts, work.shift))
        await db.commit()
    deleted = await events(work, 'work.deleted')
    assert {e['resource_type'] for e in deleted} == {'shift', 'prediction_run'}
    run_event = next(e for e in deleted if e['resource_type'] == 'prediction_run')
    assert run_event['resource_id'] == rid and run_event['operation_id'] == work.actor.operation_id
    assert not await work.c.fetchval('SELECT EXISTS(SELECT FROM public.prediction_runs WHERE id=$1)', rid)


@pytest.mark.asyncio
async def test_history_keeps_original_owner_after_run_and_account_deletion(work):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        run = optimization(work)
        db.add(run)
        await db.commit()
        run.status = 'failed'
        await db.commit()
        await db.delete(run)
        await db.commit()
    await work.c.execute('DELETE FROM public.users WHERE id=$1', work.owner)
    row = (await events(work, 'simulation.failed'))[0]
    assert row['owner_user_id'] == work.owner
    assert row['resource_agency_id'] == work.agency
    assert row['actor_kind'] == 'system'


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['prediction', 'optimization'])
async def test_database_rejects_reassignment_of_operation_link(work, kind):
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        run = prediction(work) if kind == 'prediction' else optimization(work)
        db.add(run)
        await db.commit()
    with pytest.raises(CheckViolationError, match='audit operation is immutable'):
        await work.c.execute(f'UPDATE public.{kind}_runs SET audit_operation_id=$1 WHERE id=$2', uuid4(), run.id)


@pytest.mark.asyncio
async def test_operator_maintenance_uses_a_system_operation_without_a_login(work):
    async with work.sessions() as db:
        op = bind_system_work(db)
        analysis = YearlyAnalysis(name='System maintenance', features={'_owner_user_id': str(work.owner)})
        db.add(analysis)
        await db.flush()
        db.info['audit_parent_run'] = analysis
        db.add_all([prediction(work), prediction(work)])
        await db.commit()
        analysis.features = {**analysis.features, 'results': {'private': 'saved data'}}
        await db.commit()
    rows = await events(work)
    assert [e['action'] for e in rows] == ['work.created', 'simulation.submitted', 'work.updated']
    assert all(e['actor_kind'] == 'system' and e['operation_id'] == op for e in rows)
    assert all(e['session_id'] is e['actor_user_id'] is None for e in rows)
    assert all(e['owner_user_id'] == work.owner for e in rows)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['prediction', 'optimization'])
async def test_failure_supervisors_commit_one_safe_terminal_event(work, monkeypatch, kind):
    from app.services import prediction as prediction_service
    from app.services.optimization_process import mark_worker_failed
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        run = prediction(work) if kind == 'prediction' else optimization(work)
        db.add(run)
        await db.commit()
    monkeypatch.setattr('app.database.AsyncSessionLocal', work.sessions)
    monkeypatch.setattr(prediction_service, 'AsyncSessionLocal', work.sessions)
    for _ in range(2):
        if kind == 'prediction':
            await prediction_service.mark_prediction_jobs_failed([(run.id, None)], 'Private timeout details')
        else:
            await mark_worker_failed(run.id, 'Private worker exception')
    failed = await events(work, 'simulation.failed')
    assert len(failed) == 1
    assert failed[0]['reason_code'] == ('worker_failed' if kind == 'optimization' else 'calculation_failed')
    assert 'Private' not in json.dumps(failed[0]['metadata'])
    assert failed[0]['operation_id'] == work.actor.operation_id


@pytest.mark.asyncio
async def test_duplicate_worker_claims_do_not_compute_or_fail_active_jobs(work, monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import prediction as prediction_service
    from app.services.optimization_worker import execute
    async with work.sessions() as db:
        db.info['work_actor'] = work.actor
        pred, opt = prediction(work), optimization(work)
        db.add_all([pred, opt])
        await db.commit()
        pred.status = opt.status = 'running'
        await db.commit()
    prepare = AsyncMock(side_effect=AssertionError('Duplicate prediction computed'))
    validate = Mock(side_effect=AssertionError('Duplicate worker validated artifacts'))
    monkeypatch.setattr(prediction_service, '_prepare_prediction', prepare)
    monkeypatch.setattr('app.services.elevation_profiles.validate_configured_release', validate)
    monkeypatch.setattr('app.database.AsyncSessionLocal', work.sessions)
    monkeypatch.setattr('app.database.engine', SimpleNamespace(dispose=AsyncMock()))
    async with work.sessions() as db:
        await prediction_service.predict_shift_consumption(db, pred.id, [.5])
        await prediction_service.predict_consumption_jobs(db, [(pred.id, None)], [.5])
    await execute(opt.id)
    prepare.assert_not_called()
    validate.assert_not_called()
    assert len(await events(work, 'simulation.started')) == 2
    assert not await events(work, 'simulation.failed')
