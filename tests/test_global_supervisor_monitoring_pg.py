"""Global monitoring, historical provenance and all-table preservation on isolated PG."""
import json
from uuid import uuid4

import pytest
import pytest_asyncio

from app.services.supervisor_provisioning import set_supervisor_role
from test_auth_sessions_pg import lifecycle, login, headers  # noqa: F401
from test_supervision_schema_pg import database, seed_owner  # noqa: F401
from test_supervision_api_pg import supervision, get, CANARY  # noqa: F401
from test_support.database_preservation import database_snapshot, assert_database_preserved


@pytest_asyncio.fixture
async def global_monitor(supervision):
    x = supervision
    await set_supervisor_role(x.db.admin_sessions, user_id=x.user, role='supervisor', reason='Isolated global monitor')
    x.auth = headers(await login(x))
    return x


async def convert(x, target=None, *, role='supervisor', agency_id=None):
    return await set_supervisor_role(x.db.admin_sessions, user_id=target or x.data.owner, role=role,
                                    agency_id=agency_id, reason='Isolated historical attribution')


def details(d):
    return {'prediction': (d.legacy, '/runs/prediction/'), 'optimization': (d.opt, '/runs/optimization/'),
            'analysis': (d.analysis, '/analyses/'), **{kind:(rid, '/resources/'+kind+'/') for kind,rid in [
                ('bus-models', d.model), ('buses', d.bus), ('depots', d.depot), ('shifts', d.shift), ('auxiliary-trips', d.aux)]}}


@pytest.mark.asyncio
async def test_global_users_are_visible_searchable_paginated_and_filtered_by_current_affiliation(global_monitor):
    x, d = global_monitor, global_monitor.data
    response = await get(x, '/users')
    assert response.status_code == 200, response.text
    assert response.json()['total'] == 3
    global_user = next(item for item in response.json()['items'] if item['id'] == str(x.user))
    assert global_user['agency_id'] is global_user['agency_name'] is None
    assert global_user['agency_scope'] == 'global'
    assert 'password_hash' not in response.text
    filtered = await get(x, '/users', agency_id=x.agency)
    assert filtered.json()['items'] == [] and filtered.json()['total'] == 0
    assert (await get(x, '/users', q=x.email)).json()['total'] == 1
    detail = await get(x, f'/users/{x.user}')
    assert detail.status_code == 200 and detail.json()['read_only'] is True
    assert detail.json()['agency_scope'] == 'global'
    event = await x.c.fetchrow("SELECT * FROM public.audit_events WHERE action='supervision.detail_viewed'")
    assert event['actor_user_id'] == event['owner_user_id'] == x.user
    assert event['actor_agency_id'] is event['resource_agency_id'] is None
    agencies = await get(x, '/agencies', agency_id=x.agency)
    assert agencies.json()['items'][0]['current_user_count'] == 0


@pytest.mark.asyncio
async def test_sessions_keep_legacy_snapshots_and_global_logins_are_not_assigned_the_former_agency(global_monitor):
    x = global_monitor
    x.auth = headers(await login(x))  # two valid global devices count as one person
    response = await get(x, '/sessions', user_id=x.user)
    assert response.status_code == 200, response.text
    rows = response.json()['items']
    old = [r for r in rows if r['role_at_login'] is None]
    current = [r for r in rows if r['role_at_login'] == 'supervisor']
    assert len(old) == 1 and old[0]['agency_id_at_login'] == str(x.agency)
    assert old[0]['agency_scope_at_login'] == 'agency' and old[0]['status'] == 'revoked'
    assert len(current) == 2 and all(r['agency_scope_at_login']=='global' and r['agency_id_at_login'] is None for r in current)
    filtered = await get(x, '/sessions', user_id=x.user, agency_id=x.agency)
    assert filtered.json()['total'] == 1 and filtered.json()['items'][0]['id'] == old[0]['id']
    assert (await get(x, '/sessions', user_id=x.user, status='valid', agency_id=x.agency)).json()['total'] == 0
    overview = (await get(x, '/overview')).json()
    assert overview['active_users_last_15_minutes'] == 1
    bucket = next(b for b in overview['agency_distribution'] if b['agency_scope'] == 'global')
    assert bucket['current_users'] == 1 and bucket['active_users_last_15_minutes'] == 1 and bucket['login_successes'] == 2


@pytest.mark.asyncio
async def test_overview_separates_known_global_scope_from_unknown_history_without_losing_totals(global_monitor):
    x, d = global_monitor, global_monitor.data
    # A system/legacy login owned by today's supervisor is still unknown.
    for action in ('auth.login_succeeded', 'simulation.submitted'):
        await x.c.execute("INSERT INTO public.audit_events(category,action,outcome,actor_kind,owner_user_id,deduplication_key) VALUES('activity',$1,'succeeded','system',$2,$3)", action, x.user, str(uuid4()))
    await x.c.execute("INSERT INTO public.optimization_runs(user_id,mode,input_params,status) VALUES($1,'battery_only','{}','pending')",x.user)
    response = await get(x, '/overview')
    assert response.status_code == 200, response.text
    body = response.json();buckets = {b['agency_scope']:b for b in body['agency_distribution'] if b['agency_id'] is None}
    assert set(buckets) == {'global','unknown'}
    assert buckets['global']['current_users'] == 1 and buckets['global']['login_successes'] == 1
    assert buckets['unknown']['current_users'] == 0 and buckets['unknown']['login_successes'] == 1
    assert buckets['unknown']['simulation_submissions'] == buckets['unknown']['optimization_runs'] == 1
    assert body['login_successes'] == 3  # legacy agency login + global + unknown
    assert body['optimization_runs']['total'] == 2 and body['simulation_submissions'] == 1
    filtered = await get(x, '/overview', agency_id=d.agency)
    assert all(b['agency_scope']=='agency' and b['agency_id']==str(d.agency) for b in filtered.json()['agency_distribution'])
    assert filtered.json()['login_successes'] == 0 and filtered.json()['optimization_runs']['total'] == 1


@pytest.mark.asyncio
async def test_events_use_snapshot_actor_scope_and_keep_inspected_resource_agency_independent(global_monitor):
    x, d = global_monitor, global_monitor.data
    assert (await get(x, f'/runs/prediction/{d.pred}')).status_code == 200
    response = await get(x, '/events', actor_user_id=x.user, action='supervision.detail_viewed', agency_id=d.agency)
    assert response.status_code == 200 and response.json()['total'] == 1
    item = response.json()['items'][0]
    assert item['actor_agency_scope'] == 'global' and item['actor_agency_id'] is None
    assert item['resource_agency_id'] == str(d.agency)
    assert (await get(x, '/events', actor_user_id=x.user, action='supervision.detail_viewed', actor_agency_id=d.agency)).json()['total'] == 0
    old = await get(x, '/events', actor_user_id=x.user, action='auth.login_succeeded', actor_agency_id=x.agency)
    assert old.json()['total'] == 1 and old.json()['items'][0]['actor_agency_scope'] == 'agency'


@pytest.mark.asyncio
@pytest.mark.parametrize('finalized', [False, True])
async def test_all_preserved_resources_keep_agency_filters_details_and_raw_payloads_after_conversion(global_monitor, finalized):
    x, d = global_monitor, global_monitor.data
    before = {kind:(await get(x, prefix+str(rid))).json() for kind,(rid,prefix) in details(d).items()}
    result = await convert(x)
    assert result.preserved_resources == 8
    if finalized:
        from test_global_supervisor_schema_pg import final
        snapshot = await database_snapshot(x.c)
        await final(x.c)
        await final(x.c)
        assert_database_preserved(snapshot, await database_snapshot(x.c))
        assert await x.c.fetchval("SELECT convalidated FROM pg_constraint WHERE conrelid='public.users'::regclass AND conname='users_global_supervisor_check'")
    for kind,(rid,prefix) in details(d).items():
        response = await get(x, prefix+str(rid))
        assert response.status_code == 200, (kind,response.text)
        body = response.json()
        assert body['agency_id'] == str(d.agency) and body['agency_name'] == 'Agency A'
        assert body['agency_context_source'] == 'preserved_before_global_scope'
        p = body['agency_provenance']
        assert p['owner_user_id'] == str(d.owner) and p['operation_id'] == str(result.operation_id)
        assert p['agency_id'] == str(d.agency) and p['basis']=='owner_affiliation_before_global_scope'
        for field in ('inputs','results','related_data','references','availability','owner_user_id'):
            assert body[field] == before[kind][field], (kind,field)
        path = '/runs' if kind in ('prediction','optimization') else '/analyses' if kind=='analysis' else '/resources/'+kind
        filters = dict(user_id=d.owner, agency_id=d.agency, agency_context_source='preserved_before_global_scope')
        if path=='/runs':filters['kind'] = kind
        listing = await get(x, path, **filters)
        assert listing.status_code == 200 and str(rid) in {r['id'] for r in listing.json()['items']}, listing.text
        assert (await get(x, path, agency_id=d.other_agency, user_id=d.owner)).json()['total'] == 0
    recorded = (await get(x, f'/runs/prediction/{d.pred}')).json()
    assert recorded['agency_context_source'] == 'recorded' and recorded['agency_provenance'] is None
    assert (await get(x, '/users', agency_id=d.agency)).json()['total'] == 0
    agency = (await get(x, '/agencies', agency_id=d.agency)).json()['items'][0]
    assert agency['current_user_count'] == 0 and 'current_work_counts' not in agency
    overview = (await get(x, '/overview', agency_id=d.agency)).json()
    assert overview['current_work_counts']['prediction'] == 2
    assert overview['prediction_runs']['total'] == 2 and overview['optimization_runs']['total'] == 1
    assert CANARY not in json.dumps(recorded)


@pytest.mark.asyncio
async def test_preserved_labels_survive_agency_rename_and_demotion_repromotion(global_monitor):
    x, d = global_monitor, global_monitor.data
    first = await convert(x)
    provenance = await x.c.fetch('SELECT * FROM public.supervision_agency_provenance ORDER BY resource_kind,resource_id')
    await x.c.execute("UPDATE public.gtfs_agencies SET agency_name='Renamed live agency' WHERE id=$1", d.agency)
    await convert(x, role='analyst', agency_id=d.other_agency)
    await convert(x)
    for rid,prefix in details(d).values():
        body = (await get(x,prefix+str(rid))).json()
        assert body['agency_id']==str(d.agency) and body['agency_name']=='Agency A'
        assert body['agency_provenance']['operation_id']==str(first.operation_id)
    assert await x.c.fetch('SELECT * FROM public.supervision_agency_provenance ORDER BY resource_kind,resource_id') == provenance


@pytest.mark.asyncio
async def test_provenance_stays_readable_after_live_agency_disappears(global_monitor):
    x, d = global_monitor, global_monitor.data
    await convert(x)
    # A standalone legacy optimization has no GTFS dependencies to cascade.
    orphan = await x.c.fetchval("INSERT INTO public.optimization_runs(user_id,mode,input_params,results,status) VALUES($1,'battery_only','{}','{\"saved\":42}','completed') RETURNING id", d.other)
    await convert(x, d.other)
    await x.c.execute('DELETE FROM public.gtfs_agencies WHERE id=$1', d.other_agency)
    response = await get(x, f'/runs/optimization/{orphan}')
    assert response.status_code == 200,response.text
    body = response.json()
    assert body['agency_context_source']=='preserved_before_global_scope'
    assert body['agency_id']==str(d.other_agency) and body['agency_name']=='Agency B'
    assert body['agency_provenance']['owner_user_id']==str(d.other)
    assert body['owner_user_id']==str(d.other)
    assert body['results']=={'saved':42}


@pytest.mark.asyncio
async def test_monitoring_reads_preserve_every_table_and_existing_history(global_monitor):
    x,d = global_monitor,global_monitor.data
    await convert(x)
    await x.c.execute('CREATE SCHEMA monitoring_extra; CREATE TABLE monitoring_extra.saved(id bigserial PRIMARY KEY,payload bytea,data jsonb)')
    try:
        await x.c.execute("INSERT INTO monitoring_extra.saved(payload,data) VALUES($1,$2)", b'\x00\xff', json.dumps({'saved':[None,3.14159,'unchanged']}))
        await x.c.execute("SELECT lo_from_bytea(0,decode('00ff','hex'))")
        old_events = await x.c.fetch('SELECT * FROM public.audit_events ORDER BY id')
        sessions = await x.c.fetch('SELECT * FROM public.auth_sessions ORDER BY id')
        before = await database_snapshot(x.c)
        for path in ['/overview','/agencies','/users','/sessions','/events','/runs','/analyses',f'/users/{d.owner}',f'/events/{d.event}',
                     *[prefix+str(rid) for rid,prefix in details(d).values()]]:
            response = await get(x,path)
            assert response.status_code==200,(path,response.text)
        after = await database_snapshot(x.c)
        assert await x.c.fetch('SELECT * FROM public.audit_events WHERE id=ANY($1::uuid[]) ORDER BY id',[r['id'] for r in old_events]) == old_events
        for old,new in zip(sessions,await x.c.fetch('SELECT * FROM public.auth_sessions ORDER BY id'),strict=True):
            expected=dict(old)
            if new['user_id']==x.user:
                assert new['last_seen_at']>=old['last_seen_at'];expected['last_seen_at']=new['last_seen_at']
            assert dict(new)==expected
        for name in ('public.audit_events','public.auth_sessions'):
            before['tables'].pop(name);after['tables'].pop(name)
        assert_database_preserved(before,after)
    finally:
        await x.c.execute('DROP SCHEMA monitoring_extra CASCADE; SELECT lo_unlink(oid) FROM pg_largeobject_metadata')


@pytest.mark.asyncio
async def test_invalid_ordinary_null_identity_fails_closed_without_leaking_data(global_monitor):
    x,d = global_monitor,global_monitor.data
    await x.c.execute('ALTER TABLE public.users DROP CONSTRAINT users_agency_check')
    await x.c.execute('UPDATE public.users SET company_id=NULL WHERE id=$1',d.other)
    response = await get(x,'/users')
    assert response.status_code==503 and 'email' not in response.text


@pytest.mark.asyncio
async def test_actual_creation_snapshot_wins_over_provenance_and_owner_changes_are_explicit(global_monitor):
    x,d = global_monitor,global_monitor.data
    # Deliberate operator-only fixture evidence tests precedence, including the
    # conservative behavior if a resource was subsequently reassigned manually.
    operation = uuid4()
    await x.c.execute("INSERT INTO public.supervision_agency_provenance(resource_kind,resource_id,owner_user_id,agency_id,agency_name,operation_id) VALUES('prediction',$1,$2,$3,'Historical B',$4)",
                      d.pred,d.other,d.other_agency,operation)
    body = (await get(x,f'/runs/prediction/{d.pred}')).json()
    assert body['agency_id']==str(d.agency) and body['agency_name']=='Agency A'
    assert body['agency_context_source']=='recorded'
    assert body['owner_user_id']==str(d.owner)
    assert body['agency_provenance']['owner_user_id']==str(d.other)
    assert 'provenance_owner_mismatch' in body['integrity_warnings']
    assert (await get(x,'/runs',kind='prediction',agency_context_source='preserved_before_global_scope')).json()['total']==0


@pytest.mark.asyncio
async def test_missing_provenance_is_unknown_and_reading_never_backfills_it(global_monitor):
    x,d = global_monitor,global_monitor.data
    # Already-global/imported legacy work has no verified former affiliation.
    unknown = await x.c.fetchval("INSERT INTO public.optimization_runs(user_id,mode,input_params,results,status) VALUES($1,'battery_only','{}','{\"saved\":42}','completed') RETURNING id",x.user)
    response = await get(x,f'/runs/optimization/{unknown}')
    assert response.status_code==200,response.text
    body=response.json()
    assert body['agency_id'] is None and body['agency_provenance'] is None
    assert body['agency_context_source']=='unknown' and 'unknown_agency' in body['integrity_warnings']
    assert await x.c.fetchval('SELECT count(*) FROM public.supervision_agency_provenance')==0
    assert (await get(x,'/runs',kind='optimization',user_id=x.user,agency_context_source='unknown')).json()['total']==1
    assert (await get(x,'/runs',kind='optimization',user_id=x.user,agency_id=x.agency)).json()['total']==0


@pytest.mark.asyncio
async def test_session_and_event_global_snapshots_remain_global_after_later_demotion(global_monitor):
    x,d = global_monitor,global_monitor.data
    # Convert a different user so the inspecting actor keeps its own global role.
    await x.c.execute('UPDATE public.users SET password_hash=(SELECT password_hash FROM public.users WHERE id=$1) WHERE id=$2',x.user,d.other)
    await convert(x,d.other)
    email=await x.c.fetchval('SELECT email FROM public.users WHERE id=$1',d.other)
    from test_auth_sessions_pg import PASSWORD
    response=await x.client.post('/auth/login',json={'email':email,'password':PASSWORD})
    assert response.status_code==200,response.text
    await convert(x,d.other,role='viewer',agency_id=d.other_agency)
    row=(await get(x,'/users/'+str(d.other))).json()
    assert row['agency_scope']=='agency' and row['role']=='viewer'
    sessions=(await get(x,'/sessions',user_id=d.other)).json()['items']
    assert len(sessions)==1 and sessions[0]['role_at_login']=='supervisor'
    assert sessions[0]['agency_scope_at_login']=='global' and sessions[0]['status']=='revoked'
    events=(await get(x,'/events',actor_user_id=d.other,action='auth.login_succeeded')).json()['items']
    assert len(events)==1 and events[0]['actor_agency_scope']=='global' and events[0]['actor_role']=='supervisor'


@pytest.mark.asyncio
async def test_yearly_provenance_and_saved_results_survive_a_deleted_owner_without_changing_fks(global_monitor):
    x=global_monitor
    agency,owner=await seed_owner(x.c)
    analysis=await x.c.fetchval("INSERT INTO public.yearly_analysis(name,features) VALUES('Historical annual',$1) RETURNING id",
                              json.dumps({'_owner_user_id':str(owner),'results':{'saved_energy':42}}))
    await convert(x,owner)
    await x.c.execute('DELETE FROM public.users WHERE id=$1',owner)
    await x.c.execute('DELETE FROM public.gtfs_agencies WHERE id=$1',agency)
    response=await get(x,f'/analyses/{analysis}')
    assert response.status_code==200,response.text
    body=response.json()
    assert body['agency_context_source']=='preserved_before_global_scope'
    assert body['agency_id']==str(agency) and body['agency_name']=='Original agency'
    assert body['agency_provenance']['owner_user_id']==str(owner)
    assert body['results']=={'results':{'saved_energy':42}}
    user_ref=next(r for r in body['references'] if r['kind']=='users')
    assert user_ref['id']==str(owner) and user_ref['available'] is False and user_ref['detail_url'] is None
