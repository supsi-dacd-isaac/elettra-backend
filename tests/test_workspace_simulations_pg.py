"""Simulation submission, worker sessions and supervisor attribution on real PostgreSQL."""
import json
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.workspaces import SCOPED_TABLES, WorkspaceContext, bind_job_workspace, bind_workspace
from app.models import OptimizationRuns, PredictionRuns
from app.services import prediction, simulation_recovery, supervision_context
from app.schemas.supervision import RunFilters
from app.services.supervision_runs import run_page, run_status_counts
from app.services.supervision_privacy import event_metadata
from app.services.work_audit import WorkActor, WorkAuditAsyncSession, WorkAuditSession
from test_workspace_api_pg import BASE, RUNTIME, active, database, lifecycle


@pytest_asyncio.fixture
async def simulations(active):
    x = active
    tables = ', '.join('public.' + name for name in SCOPED_TABLES)
    await x.c.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON {tables} TO {RUNTIME}')
    await x.c.execute(f'GRANT SELECT ON public.gtfs_routes TO {RUNTIME}')
    response = await x.client.post(BASE, headers=x.auth, json={'agency_id': str(x.other_agency)})
    x.first = WorkspaceContext(x.initial, x.user, x.agency)
    x.second = WorkspaceContext(UUID(response.json()['id']), x.user, x.other_agency)
    x.factory = async_sessionmaker(x.db.sessions.kw['bind'], class_=WorkAuditAsyncSession,
                                   sync_session_class=WorkAuditSession, expire_on_commit=False)
    x.runs = {}
    for context in (x.first, x.second):
        async with x.factory() as db:
            await bind_workspace(db, context)
            model = await db.scalar(text("INSERT INTO buses_models(name,user_id) VALUES('Model',:user) RETURNING id"), {'user': x.user})
            bus = await db.scalar(text("INSERT INTO buses(name,user_id,bus_model_id) VALUES('Bus',:owner,:model) RETURNING id"),
                                  {'owner':x.user, 'model':model})
            shift = await db.scalar(text("INSERT INTO shifts(name,bus_id) VALUES('Workday',:bus) RETURNING id"), {'bus':bus})
            operation = uuid4()
            db.info['work_actor'] = WorkActor(x.user, 'analyst', context.agency_id, 'Original agency', None, operation, operation)
            run = PredictionRuns(user_id=x.user, shift_id=shift, bus_model_id=model, model_name='synthetic',
                                 external_temp_celsius=10, status='pending')
            db.add(run)
            await db.commit()
            x.runs[context] = run
    return x


@pytest.mark.asyncio
async def test_prediction_worker_after_switch_and_supervisor_history(simulations, monkeypatch):
    x = simulations
    run = x.runs[x.second]
    other = x.runs[x.first]
    monkeypatch.setattr(prediction, 'AsyncSessionLocal', x.factory)
    switched = await x.client.put(f'{BASE}/preference/{x.first.id}', headers=x.auth)
    assert switched.status_code == 204

    async def complete(db, jobs, quantiles):
        assert await db.get(PredictionRuns, other.id) is None
        job = await db.get(PredictionRuns, jobs[0][0])
        job.status = 'running'
        await db.commit()
        job.status = 'completed'
        job.summary = {'temperature': 10}
        await db.commit()

    await prediction._run_prediction_batch_background([(run.id, None)], [], complete, label='workspace test')
    path = f'/api/v1/simulation/prediction-runs/{run.id}'
    response = await x.client.get(path, headers={**x.auth, 'X-Workspace-ID': str(x.second.id)})
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'completed'
    for workspace in (x.first.id, x.foreign):
        assert (await x.client.get(path, headers={**x.auth, 'X-Workspace-ID': str(workspace)})).status_code == 404

    async with x.factory() as db:
        await bind_workspace(db, WorkspaceContext(x.foreign, x.other_user, x.other_agency))
        assert await db.get(PredictionRuns, run.id) is None

    events = await x.c.fetch("""SELECT action, resource_agency_id, metadata->>'workspace_id' AS workspace
        FROM public.audit_events WHERE operation_id=$1""", run.audit_operation_id)
    assert {r['action'] for r in events} == {'simulation.submitted', 'simulation.started', 'simulation.completed'}
    assert all(r['workspace'] == str(x.second.id) and r['resource_agency_id'] == x.other_agency for r in events)
    assert event_metadata('simulation.completed', {'workspace_id': str(x.second.id)})['workspace_id'] == str(x.second.id)
    assert 'workspace_id' not in event_metadata('simulation.completed', {'workspace_id': 'untrusted'})
    async with x.db.admin_sessions() as db:
        for kind, resource, source in [('prediction', run.id, 'recorded'), ('bus-models', run.bus_model_id, 'workspace')]:
            context = supervision_context.work_context(kind)
            row = (await db.execute(select(context).where(context.c.id == resource))).one()
            assert (row.workspace_id, row.agency_id, row.agency_context_source) == (x.second.id, x.other_agency, source)
            assert not row.agency_conflict


@pytest.mark.asyncio
async def test_cross_workspace_references_and_recovery(simulations, monkeypatch):
    x = simulations
    first, second = x.runs[x.first], x.runs[x.second]
    async with x.factory() as db:
        with pytest.raises(ValueError, match='single assigned workspace'):
            await bind_job_workspace(db, 'prediction', [first.id, second.id])
        with pytest.raises(ValueError, match='single assigned workspace'):
            await bind_job_workspace(db, 'prediction', [uuid4()])
    async with x.factory() as db:
        await bind_workspace(db, x.second)
        for inputs in ({'shift_ids': [str(first.shift_id)]}, {'reference_prediction_run_ids': {str(second.shift_id): str(first.id)}},
                       {'basis_run_ids': {'mean': str(uuid4())}}):
            with pytest.raises(DBAPIError) as failure:
                await db.execute(text("""INSERT INTO public.optimization_runs(user_id,mode,input_params)
                    VALUES(:owner,'joint',CAST(:params AS jsonb))"""), {'owner': x.user, 'params': json.dumps(inputs)})
            assert failure.value.orig.sqlstate == '23514'
            await db.rollback()
        job = OptimizationRuns(user_id=x.user, mode='joint', input_params={'shift_ids': [str(second.shift_id)]}, status='pending')
        db.add(job)
        await db.commit()
        job_id = job.id
        assert job.agency_id_at_creation == x.other_agency
        analysis = await db.scalar(text("""INSERT INTO yearly_analysis(name,optimization_run_id,features)
            VALUES('Year',:opt,CAST(:features AS jsonb)) RETURNING id"""),
            {'opt': job.id, 'features': json.dumps({'_owner_user_id':str(x.user), 'config':{'shift_ids':[str(second.shift_id)]}})})
        await db.execute(text("""INSERT INTO yearly_analysis_weather_revisions(yearly_analysis_id, previous_features,
            previous_prediction_run_ids) VALUES(:analysis,'{}',CAST(:runs AS jsonb))"""),
            {'analysis':analysis, 'runs':json.dumps([str(second.id)])})
        await db.commit()
        with pytest.raises(DBAPIError) as failure:
            await db.execute(text("UPDATE yearly_analysis_weather_revisions SET new_prediction_run_ids=CAST(:runs AS jsonb)"),
                             {'runs':json.dumps([str(first.id)])})
        assert failure.value.orig.sqlstate == '23514'
        await db.rollback()

    # Emulate a pre-migration row whose ownership could never be established.
    unassigned = await x.c.fetchval("""INSERT INTO public.optimization_runs(user_id,mode,input_params)
        VALUES($1,'joint','{}') RETURNING id""", x.user)
    monkeypatch.setattr('app.database.AsyncSessionLocal', x.factory)
    async with x.factory() as directory:
        assert await simulation_recovery.reconcile_interrupted_simulation_jobs(directory) == (2, 1)
        assert await simulation_recovery.reconcile_interrupted_simulation_jobs(directory) == (0, 0)
    assert await x.c.fetchval('SELECT status FROM public.optimization_runs WHERE id=$1', unassigned) == 'pending'
    assert await x.c.fetchval("SELECT metadata->>'workspace_id' FROM public.audit_events WHERE resource_id=$1 AND action='simulation.failed'", job_id) == str(x.second.id)
    async with x.factory() as db:
        await bind_job_workspace(db, 'optimization', [job_id])
        assert (await db.get(OptimizationRuns, job_id)).status == 'failed'


@pytest.mark.asyncio
async def test_scoped_optimization_worker_and_protected_historical_dependants(simulations, monkeypatch):
    from app.services.optimization_process import mark_worker_failed, worker_timeout_seconds
    from app.services.yearly_weather_recalculation import AnalysisWeatherResolutionError, _depot_point_for_analysis
    from app.models import YearlyAnalysis
    x = simulations
    async with x.factory() as db:
        await bind_workspace(db, x.second)
        job = OptimizationRuns(user_id=x.user, mode='joint', input_params={'optimization_time_budget_seconds': 5})
        db.add(job)
        await db.commit()
        job_id = job.id
    monkeypatch.setattr('app.database.AsyncSessionLocal', x.factory)
    assert await worker_timeout_seconds(job_id) <= 65
    await mark_worker_failed(job_id, 'synthetic worker failure')
    async with x.factory() as db:
        await bind_workspace(db, x.first)
        assert await db.get(OptimizationRuns, job_id) is None
        stop = await db.scalar(text("INSERT INTO gtfs_stops(stop_id,stop_lat,stop_lon) VALUES('depot',46,8) RETURNING id"))
        await db.execute(text("INSERT INTO depots(name,user_id,stop_id) VALUES('Home',:user,:stop)"),
                         {'user':x.user,'stop':stop})
        await db.commit()
    # An unassigned historical row still references the optimization. PostgreSQL
    # must not detach that row through ON DELETE SET NULL when the user deletes.
    historical = await x.c.fetchval("""INSERT INTO public.yearly_analysis(name,optimization_run_id)
        VALUES('Historical', $1) RETURNING id""", job_id)
    async with x.factory() as db:
        await bind_job_workspace(db, 'optimization', [job_id])
        assert (await db.get(OptimizationRuns, job_id)).status == 'failed'
        assert await db.get(YearlyAnalysis, historical) is None
        with pytest.raises(AnalysisWeatherResolutionError, match='workspace has no candidate depot'):
            await _depot_point_for_analysis(db, YearlyAnalysis(id=uuid4(),features={}), x.user)
        with pytest.raises(DBAPIError) as failure:
            await db.execute(text('DELETE FROM optimization_runs WHERE id=:id'), {'id':job_id})
        assert failure.value.orig.sqlstate == '23503'
        await db.rollback()
    assert await x.c.fetchval('SELECT optimization_run_id FROM public.yearly_analysis WHERE id=$1', historical) == job_id


@pytest.mark.asyncio
async def test_legacy_mapper_preserves_native_workspace_assignments(simulations):
    from app.services.workspace_backfill import BackfillBlocked, checkpoint
    x = simulations
    with pytest.raises(BackfillBlocked, match='legacy_checkpoint_after_workspace_writes'):
        await checkpoint(x.db.admin_sessions, apply=True)
    assert await x.c.fetchval("SELECT count(*) FROM public.workspace_resource_links") == 0
    assert await x.c.fetchval("SELECT personal_workspace_id FROM public.prediction_runs WHERE id=$1",
                              x.runs[x.second].id) == x.second.id


@pytest.mark.asyncio
async def test_mapped_prediction_retains_its_result_and_worker_identity(active):
    from app.services.workspace_backfill import checkpoint
    x = active
    c = x.c
    await c.execute(f"GRANT SELECT ON {', '.join('public.' + name for name in SCOPED_TABLES)} TO {RUNTIME}")
    await c.execute(f'GRANT SELECT ON public.gtfs_routes TO {RUNTIME}')
    model = await c.fetchval("INSERT INTO public.buses_models(name,user_id) VALUES('Old model',$1) RETURNING id", x.user)
    bus = await c.fetchval("INSERT INTO public.buses(name,user_id,bus_model_id) VALUES('Old bus',$1,$2) RETURNING id", x.user, model)
    shift = await c.fetchval("INSERT INTO public.shifts(name,bus_id) VALUES('Old shift',$1) RETURNING id", bus)
    run = await c.fetchval("""INSERT INTO public.prediction_runs(user_id,shift_id,bus_model_id,model_name,
        external_temp_celsius,status,summary) VALUES($1,$2,$3,'legacy',10,'completed','{"energy_kwh":13}')
        RETURNING id""", x.user, shift, model)
    await checkpoint(x.db.admin_sessions, apply=True)
    second = (await x.client.post(BASE, headers=x.auth, json={'agency_id': str(x.other_agency)})).json()['id']
    path = f'/api/v1/simulation/prediction-runs/{run}'
    response = await x.client.get(path, headers={**x.auth, 'X-Workspace-ID': str(x.initial)})
    assert response.status_code == 200, response.text
    assert response.json()['summary'] == {'energy_kwh': 13}
    assert (await x.client.get(path, headers={**x.auth, 'X-Workspace-ID': second})).status_code == 404
    async with x.db.sessions() as db:
        await bind_job_workspace(db, 'prediction', [run])
        assert db.info['personal_workspace'].id == x.initial
        assert (await db.get(PredictionRuns, run)).id == run
    assert await c.fetchval('SELECT personal_workspace_id FROM public.prediction_runs WHERE id=$1', run) is None
    async with x.db.admin_sessions() as db:
        filters = RunFilters(kind='prediction', agency_id=x.agency, agency_context_source='workspace')
        rows, total = await run_page(db, filters, (None, None))
        assert total == 1 and [row['id'] for row in rows] == [run]
        assert rows[0]['agency_context_source'] == 'workspace'
        counts = await run_status_counts(db, 'prediction', (None, None), x.agency)
        assert [(agency, status, n) for agency, _, status, n in counts] == [(x.agency, 'completed', 1)]
