"""Ordered backfill checkpoints on the guarded, synthetic PostgreSQL fixture."""
import asyncio
import json
import os
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio

from app.services.workspace_backfill import BackfillBlocked, checkpoint
from scripts.workspace_backfill import main
from test_supervision_schema_pg import ROOT, database, event, seed_owner
from test_workspace_preflight_pg import seed
from test_workspace_storage_pg import installed, workspace, link
from test_support.database_preservation import database_snapshot

MIGRATION = ROOT / 'db/migrations/020_workspace_backfill_decisions.sql'


@pytest_asyncio.fixture
async def prepared(installed):
    await installed.connection.execute(MIGRATION.read_text())
    return installed


async def state(c):
    return {(r['subject_kind'], r['subject_id']): dict(r) for r in await c.fetch(
        'SELECT * FROM public.workspace_backfill_decisions')}


@pytest.mark.asyncio
async def test_initial_workspace_isolation_idempotence_and_original_data_preservation(prepared):
    db = prepared
    c = db.connection
    agency, user, model, bus, shift, analysis, optimization, prediction = await seed(c)
    _, second = await seed_owner(c)
    await c.execute("UPDATE users SET role='viewer',company_id=$1 WHERE id=$2", agency, second)
    _, admin = await seed_owner(c)
    await c.execute("UPDATE users SET role='admin' WHERE id=$1", admin)
    _, supervisor = await seed_owner(c)
    await c.execute("UPDATE users SET role='supervisor',company_id=NULL WHERE id=$1", supervisor)
    await event(c, owner_user_id=user, resource_agency_id=agency, resource_agency_name='Historical company')
    await c.fetchval('SELECT lo_from_bytea(0, $1)', b'original scientific artifact')
    await c.execute('UPDATE public.prediction_runs SET summary=$2::jsonb WHERE id=$1', prediction, '{"energy_kwh":13}')
    before = await database_snapshot(c)
    preview = await checkpoint(db.admin_sessions)
    assert preview['counts'] == dict(initial_workspace=3, global_supervisor=1, mapped=6)
    assert before == await database_snapshot(c)

    first = await checkpoint(db.admin_sessions, apply=True, owners_per_batch=2)
    assert 0 < first['pending_decisions'] < preview['pending_decisions']
    first_journal = await state(c)
    # Simulate exiting after a successful checkpoint and resuming later.
    last = await checkpoint(db.admin_sessions, apply=True)
    assert last['pending_decisions'] == 0
    journal = await state(c)
    assert all(journal[k] == v for k, v in first_journal.items())
    initial = journal['account', user]['workspace_id']
    assert initial != journal['account', second]['workspace_id']
    assert journal['account', supervisor]['workspace_id'] is None
    for kind, uid in [('model', model), ('bus', bus), ('shift', shift), ('analysis', analysis),
                      ('optimization', optimization), ('prediction', prediction)]:
        assert journal[kind, uid]['workspace_id'] == initial
    after = await database_snapshot(c)
    mutable = {'public.personal_workspaces', 'public.workspace_resource_links', 'public.workspace_backfill_decisions'}
    assert {k for k in before['tables'] if before['tables'][k] != after['tables'][k]} == mutable
    assert {k: v for k, v in before.items() if k != 'tables'} == {k: v for k, v in after.items() if k != 'tables'}
    await c.execute(MIGRATION.read_text())
    assert (await checkpoint(db.admin_sessions, apply=True))['recorded_this_batch'] == 0
    assert after == await database_snapshot(c)


@pytest.mark.asyncio
async def test_missing_foreign_malformed_and_derived_only_rows_remain_unassigned(prepared):
    c = prepared.connection
    _, user, model, bus, shift, analysis, opt, pred = await seed(c)
    _, foreign = await seed_owner(c)
    orphan = await c.fetchval("INSERT INTO yearly_analysis(name) VALUES('orphan') RETURNING id")
    await c.execute('UPDATE shifts SET bus_id=NULL WHERE id=$1', shift)
    await c.execute('UPDATE buses SET user_id=$1 WHERE id=$2', foreign, bus)
    invalid = await c.fetchval("""INSERT INTO optimization_runs(user_id,mode,input_params)
        VALUES($1,'battery_only','{"shift_ids":["invalid"]}') RETURNING id""", user)
    await checkpoint(prepared.admin_sessions, apply=True)
    journal = await state(c)
    for key in [('bus',bus),('shift',shift),('analysis',analysis),('optimization',opt),
                ('prediction',pred),('analysis',orphan),('optimization',invalid)]:
        assert journal[key]['disposition'] == 'preserved_unassigned'
        assert journal[key]['reasons']
        assert journal[key]['workspace_id'] is None
    assert journal['shift', shift]['reasons'] == ['legacy_access_unproved']
    assert journal['optimization', opt]['reasons'] == ['dependency_unassigned']
    assert journal['bus', bus]['classification'] == 'conflicting'
    assert journal['analysis', orphan]['classification'] == 'missing'
    assert journal['optimization', invalid]['classification'] == 'invalid'
    assert journal['model', model]['disposition'] == 'mapped'


@pytest.mark.asyncio
async def test_uninspected_embedded_refs_are_preserved_including_cyclic_dependants(prepared):
    c = prepared.connection
    _, _, _, _, shift, analysis, opt, pred = await seed(c)
    await c.execute("UPDATE optimization_runs SET input_params=input_params || jsonb_build_object('basis_source_run_id',$1::text)", str(uuid4()))
    await checkpoint(prepared.admin_sessions, apply=True)
    journal = await state(c)
    assert journal['optimization', opt]['reasons'] == ['embedded_references_require_review']
    assert journal['analysis', analysis]['reasons'] == ['dependency_unassigned']
    assert journal['prediction', pred]['workspace_id'] is None
    assert journal['shift', shift]['workspace_id'] is not None


@pytest.mark.asyncio
async def test_changed_evidence_and_foreign_existing_mapping_block_without_repair(prepared):
    c = prepared.connection
    _, user, model, *_ = await seed(c)
    other, _ = await seed_owner(c)
    wrong = await workspace(c, user, other)
    await link(c, wrong, user, 'model', model)
    before = await database_snapshot(c)
    with pytest.raises(BackfillBlocked, match='existing_link_conflict'):
        await checkpoint(prepared.admin_sessions, apply=True)
    assert before == await database_snapshot(c)


@pytest.mark.asyncio
async def test_previous_decisions_cannot_be_overwritten_after_legacy_writes(prepared):
    c = prepared.connection
    _, _, _, _, shift, *_ = await seed(c)
    await checkpoint(prepared.admin_sessions, apply=True)
    await c.execute('UPDATE shifts SET bus_id=NULL WHERE id=$1', shift)
    before = await database_snapshot(c)
    with pytest.raises(BackfillBlocked, match='previous_decision_drift'):
        await checkpoint(prepared.admin_sessions, apply=True)
    assert before == await database_snapshot(c)


@pytest.mark.asyncio
async def test_concurrent_source_writer_blocks_backfill_and_retry_sees_committed_data(prepared):
    c = prepared.connection
    _, _, _, _, shift, *_ = await seed(c)
    async with c.transaction():
        await c.execute('UPDATE shifts SET bus_id=NULL WHERE id=$1', shift)
        with pytest.raises(asyncpg.LockNotAvailableError) as err:
            await checkpoint(prepared.admin_sessions, apply=True)
        assert getattr(err.value, 'sqlstate', None) == '55P03'
        assert not await state(c)
    await checkpoint(prepared.admin_sessions, apply=True)
    assert (await state(c))['shift', shift]['workspace_id'] is None


@pytest.mark.asyncio
async def test_missing_journal_weakened_guards_and_nonprivate_grants_block_application(installed):
    c = installed.connection
    await seed(c)
    with pytest.raises(BackfillBlocked, match='private_journal_required'):
        await checkpoint(installed.admin_sessions)
    await c.execute(MIGRATION.read_text())
    await c.execute('GRANT SELECT(subject_id) ON public.workspace_backfill_decisions TO PUBLIC')
    with pytest.raises((BackfillBlocked, RuntimeError)):
        await checkpoint(installed.admin_sessions, apply=True)
    await c.execute('REVOKE ALL(subject_id) ON public.workspace_backfill_decisions FROM PUBLIC')
    await c.execute('ALTER TABLE public.workspace_resource_links DISABLE TRIGGER workspace_resource_links_guard')
    with pytest.raises(RuntimeError, match='workspace trigger'):
        await checkpoint(installed.admin_sessions, apply=True)
    assert not await state(c)


@pytest.mark.asyncio
async def test_cli_explicit_source_preview_apply_and_safe_output(prepared, monkeypatch, capsys):
    _, user, model, *_ = await seed(prepared.connection)
    monkeypatch.delenv('WORKSPACE_BACKFILL_DATABASE_URL', raising=False)
    assert await asyncio.to_thread(main, ['--apply']) == 1
    assert json.loads(capsys.readouterr().err)['complete'] is False
    monkeypatch.setenv('WORKSPACE_BACKFILL_DATABASE_URL', os.environ['SUPERVISION_TEST_DATABASE_URL'])
    for args, expected in [([], 'preview'), (['--apply','--owners-per-batch','1'], 'apply')]:
        assert await asyncio.to_thread(main, args) == 0
        output = capsys.readouterr().out
        assert json.loads(output)['mode'] == expected
        assert str(user) not in output and str(model) not in output


@pytest.mark.asyncio
async def test_legacy_deletion_preserves_its_journal_and_allows_another_checkpoint(prepared):
    c = prepared.connection
    _, user = await seed_owner(c)
    sql = 'INSERT INTO public.buses_models(name,user_id) VALUES($1,$2) RETURNING id'
    first = await c.fetchval(sql, 'historic', user)
    await checkpoint(prepared.admin_sessions, apply=True)
    decision = (await state(c))['model', first]
    await c.execute('DELETE FROM public.buses_models WHERE id=$1', first)
    second = await c.fetchval(sql, 'other', user)
    result = await checkpoint(prepared.admin_sessions, apply=True)
    assert result['deleted_subjects_retained'] == 1 and result['pending_decisions'] == 0
    assert result['recorded_this_batch'] == 1
    journal = await state(c)
    assert journal['model', first] == decision
    assert journal['model', second]['workspace_id'] == decision['workspace_id']


@pytest.mark.asyncio
async def test_checkpoint_rolls_back_its_workspaces_and_links_when_journal_fails(prepared, monkeypatch):
    import app.services.workspace_backfill as backfill
    c = prepared.connection
    await seed(c)
    before = await database_snapshot(c)
    persist = backfill.persist

    async def interrupted(connection, *args):
        await persist(connection, *args)
        raise RuntimeError('interrupted before commit')

    monkeypatch.setattr(backfill, 'persist', interrupted)
    with pytest.raises(RuntimeError, match='interrupted'):
        await checkpoint(prepared.admin_sessions, apply=True)
    assert before == await database_snapshot(c)
    monkeypatch.setattr(backfill, 'persist', persist)
    assert (await checkpoint(prepared.admin_sessions, apply=True))['pending_decisions'] == 0


@pytest.mark.asyncio
async def test_private_trip_stop_depot_revision_and_common_catalogue(prepared):
    c = prepared.connection
    agency, user, _, _, shift, analysis, _, pred = await seed(c)
    revision = await c.fetchval("""INSERT INTO yearly_analysis_weather_revisions
        (yearly_analysis_id,previous_features,new_prediction_run_ids,status)
        VALUES($1,'{}',$2::jsonb,'completed') RETURNING id""", analysis, json.dumps([str(pred)]))
    route = await c.fetchval("INSERT INTO gtfs_routes(route_id,agency_id) VALUES('route',$1) RETURNING id", agency)
    calendar = await c.fetchval("""INSERT INTO gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,
        friday,saturday,sunday,start_date,end_date) VALUES('days',1,1,1,1,1,0,0,'2020-01-01','2030-01-01') RETURNING id""")

    async def trip(status):
        return await c.fetchval("""INSERT INTO gtfs_trips(route_id,service_id,gtfs_service_id,trip_id,status)
            VALUES($1,$2,'days',$3,$4::public.trip_status) RETURNING id""", route, calendar, str(uuid4()), status)

    aux, common = await trip('depot'), await trip('gtfs')
    stop = await c.fetchval("INSERT INTO gtfs_stops(stop_id) VALUES('private') RETURNING id")
    shared = await c.fetchval("INSERT INTO gtfs_stops(stop_id) VALUES('shared') RETURNING id")
    depot = await c.fetchval("INSERT INTO depots(name,user_id,stop_id) VALUES('owned',$1,$2) RETURNING id", user, stop)
    await c.executemany('INSERT INTO gtfs_stops_times(trip_id,stop_id,stop_sequence) VALUES($1,$2,1)',
                        [(aux, stop), (common, shared)])
    await c.executemany('INSERT INTO shifts_structures(trip_id,shift_id,sequence_number) VALUES($1,$2,$3)',
                        [(aux, shift, 1), (common, shift, 2)])
    await checkpoint(prepared.admin_sessions, apply=True)
    journal = await state(c)
    ws = journal['account', user]['workspace_id']
    for key in [('auxiliary_trip', aux), ('private_stop', stop), ('depot', depot), ('revision', revision)]:
        assert journal[key]['workspace_id'] == ws
    assert ('private_stop', shared) not in journal and ('auxiliary_trip', common) not in journal


@pytest.mark.asyncio
@pytest.mark.parametrize('foreign_depot', [False, True])
async def test_programme_references_require_the_same_workspace(prepared, foreign_depot):
    c = prepared.connection
    agency, user, _, _, shift, *_ = await seed(c)
    _, second = await seed_owner(c)
    await c.execute('UPDATE users SET company_id=$1 WHERE id=$2', agency, second)
    depot = await c.fetchval("INSERT INTO depots(user_id,name) VALUES($1,'place') RETURNING id", second if foreign_depot else user)
    route = await c.fetchval("INSERT INTO gtfs_routes(route_id,agency_id) VALUES('route',$1) RETURNING id", agency)
    service = await c.fetchval("""INSERT INTO gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,
        friday,saturday,sunday,start_date,end_date) VALUES('days',1,1,1,1,1,0,0,'2020-01-01','2030-01-01') RETURNING id""")
    trip = await c.fetchval("""INSERT INTO gtfs_trips(route_id,service_id,gtfs_service_id,trip_id)
        VALUES($1,$2,'days','service') RETURNING id""", route, service)
    await c.execute('INSERT INTO shifts_structures(shift_id,trip_id,sequence_number) VALUES($1,$2,1)', shift, trip)
    saved = dict(version=1, weekday='monday', start_time='09:00', depot_id=str(depot), revision=1,
                 dataset=dict(gtfs_year=2026, gtfs_file_date='2026-01-01'), connections=[],
                 steps=[dict(kind='service', trip_id=str(trip)), dict(kind='return', transfer_departure='10:00', arrival='11:00')])
    await c.execute('UPDATE shifts SET programme=$2::jsonb WHERE id=$1', shift, json.dumps(saved))
    await checkpoint(prepared.admin_sessions, apply=True)
    decision = (await state(c))['shift', shift]
    assert decision['disposition'] == ('preserved_unassigned' if foreign_depot else 'mapped')
    if foreign_depot:
        assert 'owner_conflict' in decision['reasons']


@pytest.mark.asyncio
async def test_malformed_json_shapes_get_durable_exceptions_without_stopping_other_owners(prepared):
    c = prepared.connection
    _, user, model, _, shift, analysis, opt, _ = await seed(c)
    await c.execute("""UPDATE public.optimization_runs SET input_params='42'::jsonb WHERE id=$1""", opt)
    await c.execute("""UPDATE public.yearly_analysis SET features='{"config":"malformed"}'::jsonb WHERE id=$1""", analysis)
    await c.execute("""UPDATE public.shifts SET programme='["unsupported"]'::jsonb WHERE id=$1""", shift)
    result = await checkpoint(prepared.admin_sessions, apply=True)
    assert result['pending_decisions'] == 0
    journal = await state(c)
    assert journal['optimization', opt]['classification'] == journal['analysis', analysis]['classification'] == 'invalid'
    assert journal['shift', shift]['reasons'] == ['embedded_references_require_review']
    assert journal['model', model]['workspace_id'] == journal['account', user]['workspace_id']


@pytest.mark.asyncio
async def test_missing_journal_primary_key_blocks_before_population(prepared):
    c = prepared.connection
    await seed(c)
    await c.execute('ALTER TABLE public.workspace_backfill_decisions DROP CONSTRAINT workspace_backfill_decisions_pkey')
    with pytest.raises(BackfillBlocked, match='private_journal_required'):
        await checkpoint(prepared.admin_sessions, apply=True)
    assert not await c.fetchval('SELECT count(*) FROM public.personal_workspaces')
