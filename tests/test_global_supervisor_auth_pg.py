"""Global auth/account/audit on explicitly guarded disposable PostgreSQL."""
import json

import pytest
import pytest_asyncio

from app.core.auth import create_access_token
from test_auth_sessions_pg import lifecycle, login, headers, PASSWORD, NEW_PASSWORD
from test_supervision_schema_pg import database, RUNTIME, seed_owner
from test_support.database_preservation import database_snapshot


@pytest_asyncio.fixture
async def global_identity(lifecycle,monkeypatch):
    x=lifecycle
    from main import app
    from app.routers.supervision import get_supervision_sessions
    monkeypatch.setitem(app.dependency_overrides,get_supervision_sessions,lambda:x.db.sessions)
    # Explicit disposable fixture setup; production conversion remains operator-only.
    await x.c.execute("UPDATE public.users SET role='supervisor',company_id=NULL WHERE id=$1",x.user)
    await x.c.execute(f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO {RUNTIME}')
    return x


@pytest.mark.asyncio
async def test_global_login_profile_and_audit_work_without_agency_select_privilege(global_identity):
    x=global_identity
    await x.c.execute(f'REVOKE SELECT ON public.gtfs_agencies FROM {RUNTIME}')
    response=await login(x);credential=headers(response)
    profile=await x.client.get('/auth/me',headers=credential)
    assert profile.status_code==200 and profile.json()['company_id'] is None and profile.json()['role']=='supervisor'
    row=await x.c.fetchrow('SELECT * FROM public.auth_sessions')
    assert row['role_at_login']=='supervisor'
    assert row['agency_id_at_login'] is row['agency_name_at_login'] is None
    event=await x.c.fetchrow("SELECT * FROM public.audit_events WHERE action='auth.login_succeeded'")
    assert event['actor_kind']=='user' and event['actor_role']=='supervisor'
    assert event['actor_user_id']==event['owner_user_id']==x.user
    assert event['actor_agency_id'] is event['actor_agency_name'] is event['resource_agency_id'] is event['resource_agency_name'] is None
    assert PASSWORD not in str(event) and response.json()['access_token'] not in str(event)
    assert not x.audit.failed


@pytest.mark.asyncio
async def test_global_logout_is_per_device_and_token_replay_is_refused(global_identity):
    x=global_identity;first,second=headers(await login(x)),headers(await login(x))
    assert (await x.client.post('/auth/logout',headers=first)).status_code==200
    assert (await x.client.get('/auth/me',headers=first)).status_code==401
    assert (await x.client.get('/auth/me',headers=second)).status_code==200
    event=await x.c.fetchrow("SELECT * FROM public.audit_events WHERE action='auth.logout'")
    assert event['actor_user_id']==x.user and event['actor_agency_id'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['name','email','password'])
async def test_global_profile_changes_keep_scope_and_correctly_revoke_devices(global_identity,change):
    x=global_identity;first,second=headers(await login(x)),headers(await login(x))
    if change=='password':
        response=await x.client.put('/auth/me/password',headers=first,json={'current_password':PASSWORD,'new_password':NEW_PASSWORD})
    else:
        payload={'full_name':'Updated supervisor'} if change=='name' else {'email':'global-updated@example.com'}
        response=await x.client.put('/auth/me',headers=first,json=payload)
    if change == 'email':
        assert response.status_code == 422
        for credential in (first, second):
            assert (await x.client.get('/auth/me',headers=credential)).json()['email'] == x.email
        return
    assert response.status_code==200,response.text
    if change!='password':assert response.json()['company_id'] is None and response.json()['role']=='supervisor'
    for h in (first,second):assert (await x.client.get('/auth/me',headers=h)).status_code==(200 if change=='name' else 401)
    account=await x.c.fetchrow('SELECT role,company_id FROM public.users WHERE id=$1',x.user)
    assert account['role']=='supervisor' and account['company_id'] is None
    events=await x.c.fetch("SELECT * FROM public.audit_events WHERE action IN ('account.updated','account.password_changed','auth.session_revoked')")
    assert events and all(e['actor_user_id']==x.user and e['actor_agency_id'] is e['actor_agency_name'] is None for e in events)
    assert PASSWORD not in str(events) and NEW_PASSWORD not in str(events)


@pytest.mark.asyncio
async def test_global_authenticated_rejections_are_not_anonymous_or_audit_failures(global_identity):
    x=global_identity;credential=headers(await login(x))
    for method,path in [('POST','/api/v1/user/bus-models/'),('GET','/api/v1/readiness'),('DELETE','/auth/me')]:
        response=await x.client.request(method,path,headers=credential,json={} if method=='POST' else None)
        assert response.status_code==403,response.text
    events=await x.c.fetch("SELECT * FROM public.audit_events WHERE action='auth.authorization_denied'")
    assert len(events)==3
    assert all(e['actor_kind']=='user' and e['actor_role']=='supervisor' and e['actor_user_id']==x.user and e['actor_agency_id'] is e['actor_agency_name'] is None for e in events)
    assert not x.audit.failed


@pytest.mark.asyncio
async def test_global_captcha_failure_contract_and_anonymous_rejections_are_preserved(global_identity):
    from test_support.captcha import CAPTCHA_TEST_TOKEN
    x=global_identity
    for _ in range(3):assert (await login(x,password='wrong')).status_code==401
    challenged=await login(x);assert challenged.status_code==403 and challenged.json()['detail']['code']=='captcha_required'
    accepted=await login(x,captcha=CAPTCHA_TEST_TOKEN);assert accepted.status_code==200
    row=await x.c.fetchrow("SELECT * FROM public.audit_events WHERE action='auth.login_succeeded'")
    assert json.loads(row['metadata'])['captcha_verified'] is True and row['actor_agency_id'] is None
    rejected=await x.c.fetch("SELECT * FROM public.audit_events WHERE category='security'")
    assert rejected and all(e['actor_kind']=='anonymous' and e['actor_user_id'] is e['actor_agency_id'] is None for e in rejected)
    assert x.email not in str(rejected) and PASSWORD not in str(rejected)


@pytest.mark.asyncio
async def test_global_login_audit_failure_rolls_back_session_and_success(global_identity):
    x=global_identity
    await x.c.execute("ALTER TABLE public.audit_events ADD CONSTRAINT reject_success CHECK(action<>'auth.login_succeeded')")
    assert (await login(x)).status_code==503
    assert await x.c.fetchval('SELECT count(*) FROM public.auth_sessions')==0
    assert await x.c.fetchval('SELECT count(*) FROM public.audit_events')==0
    assert x.audit.failed
    await x.c.execute('ALTER TABLE public.audit_events DROP CONSTRAINT reject_success')
    assert (await login(x)).status_code==200 and not x.audit.failed


@pytest.mark.asyncio
async def test_global_profile_audit_failure_rolls_back_identity_and_keeps_session_valid(global_identity):
    x=global_identity;credential=headers(await login(x));before=await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)
    await x.c.execute("ALTER TABLE public.audit_events ADD CONSTRAINT reject_update CHECK(action<>'account.updated')")
    response=await x.client.put('/auth/me',headers=credential,json={'full_name':'Uncommitted name'})
    assert response.status_code==503
    assert await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)==before
    assert (await x.client.get('/auth/me',headers=credential)).status_code==200


@pytest.mark.asyncio
@pytest.mark.parametrize('foreign_owner',[False,True])
async def test_global_reader_keeps_actor_separate_from_saved_work_agency_and_changes_no_business_data(global_identity,foreign_owner):
    x=global_identity
    agency,owner=await seed_owner(x.c) if foreign_owner else (x.agency,x.user)
    saved=await x.c.fetchrow("INSERT INTO public.optimization_runs(user_id,mode,input_params,results,status,agency_id_at_creation,agency_name_at_creation) VALUES($1,'battery_only',$2,$3,'completed',$4,'Recorded work agency') RETURNING *",owner,json.dumps({'legacy_custom':[1,None,{'value':7}]}),json.dumps({'energy':123.456}),agency)
    credential=headers(await login(x));before=await database_snapshot(x.c)
    path='/api/v1/supervision/runs/optimization/'+str(saved['id'])
    response=await x.client.get(path,headers=credential)
    assert response.status_code==200,response.text
    assert response.json()['read_only'] is True and response.json()['agency_id']==str(agency)
    assert response.json()['owner_user_id']==str(owner)
    event=await x.c.fetchrow("SELECT * FROM public.audit_events WHERE action='supervision.detail_viewed'")
    assert event['actor_user_id']==x.user and event['actor_agency_id'] is event['actor_agency_name'] is None
    assert event['resource_agency_id']==agency and event['resource_agency_name']=='Recorded work agency'
    assert event['owner_user_id']==owner
    assert (await x.client.post('/api/v1/user/bus-models/',headers=credential,json={})).status_code==403
    after=await database_snapshot(x.c)
    for name,table in before['tables'].items():
        if name not in {'public.audit_events','public.auth_sessions','public.auth_attempt_counters'}:assert table==after['tables'][name],name
    assert await x.c.fetchrow('SELECT * FROM public.optimization_runs WHERE id=$1',saved['id'])==saved
    await x.c.execute("ALTER TABLE public.audit_events ADD CONSTRAINT reject_detail CHECK(action<>'supervision.detail_viewed') NOT VALID")
    denied=await x.client.get(path,headers=credential)
    assert denied.status_code==503 and 'legacy_custom' not in denied.text
    assert await x.c.fetchrow('SELECT * FROM public.optimization_runs WHERE id=$1',saved['id'])==saved


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['admin','analyst','viewer'])
async def test_missing_ordinary_affiliation_fails_login_and_existing_authentication(lifecycle,role):
    x=lifecycle;await x.c.execute('UPDATE public.users SET role=$1 WHERE id=$2',role,x.user)
    credential=headers(await login(x))
    # Corrupted isolated state tests runtime fail-closed behavior in addition to
    # the normal DB constraint (which prevents this state in a real schema).
    await x.c.execute('ALTER TABLE public.users DROP CONSTRAINT users_agency_check')
    await x.c.execute('UPDATE public.users SET company_id=NULL WHERE id=$1',x.user)
    session_before=await x.c.fetchrow('SELECT * FROM public.auth_sessions')
    assert (await login(x)).status_code==503
    assert (await x.client.get('/auth/me',headers=credential)).status_code==503
    assert await x.c.fetchrow('SELECT * FROM public.auth_sessions')==session_before
    assert await x.c.fetchval("SELECT count(*) FROM public.audit_events WHERE action='auth.login_succeeded'")==1


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['admin','analyst','viewer','supervisor'])
async def test_legacy_unknown_role_snapshot_stays_valid_and_is_not_backfilled(lifecycle,role):
    x=lifecycle;await x.c.execute('UPDATE public.users SET role=$1 WHERE id=$2',role,x.user)
    row=await x.c.fetchrow("INSERT INTO public.auth_sessions(user_id,agency_id_at_login,agency_name_at_login,created_at,last_seen_at,expires_at) VALUES($1,$2,'Original agency',clock_timestamp()-interval '2 minutes',clock_timestamp()-interval '2 minutes',clock_timestamp()+interval '1 hour') RETURNING *",x.user,x.agency)
    token=create_access_token({'sub':str(x.user),'sid':str(row['id']),'iat':int(row['created_at'].timestamp()),'exp':int(row['expires_at'].timestamp()),'role':'admin'})
    assert (await x.client.get('/auth/me',headers={'Authorization':'Bearer '+token})).status_code==200
    assert await x.c.fetchval('SELECT role_at_login FROM public.auth_sessions WHERE id=$1',row['id']) is None
    if role!='admin':assert (await x.client.get('/api/v1/readiness',headers={'Authorization':'Bearer '+token})).status_code==403
    response=await login(x);assert response.status_code==200
    latest=await x.c.fetchrow('SELECT * FROM public.auth_sessions ORDER BY created_at DESC,id DESC LIMIT 1')
    assert latest['role_at_login']==(None if role=='supervisor' else role)
    assert latest['agency_id_at_login']==x.agency


@pytest.mark.asyncio
async def test_stored_login_role_is_informational_not_an_authorization_grant(lifecycle):
    x=lifecycle
    await x.c.execute("UPDATE public.users SET role='viewer' WHERE id=$1",x.user)
    row=await x.c.fetchrow("INSERT INTO public.auth_sessions(user_id,role_at_login,agency_id_at_login,agency_name_at_login,expires_at) VALUES($1,'admin',$2,'Original agency',clock_timestamp()+interval '1 hour') RETURNING *",x.user,x.agency)
    token=create_access_token({'sub':str(x.user),'sid':str(row['id']),'iat':int(row['created_at'].timestamp()),'exp':int(row['expires_at'].timestamp()),'role':'admin'})
    credential={'Authorization':'Bearer '+token}
    profile=await x.client.get('/auth/me',headers=credential)
    assert profile.status_code==200 and profile.json()['role']=='viewer'
    assert (await x.client.get('/api/v1/readiness',headers=credential)).status_code==403
    assert (await x.client.post('/api/v1/user/bus-models/',headers=credential,json={})).status_code==403
    assert await x.c.fetchval('SELECT role_at_login FROM public.auth_sessions WHERE id=$1',row['id'])=='admin'


@pytest.mark.asyncio
async def test_global_identity_ignores_claimed_role_and_agency_and_rejects_legacy_jwt(global_identity):
    import jwt
    from app.core.auth import settings
    x=global_identity;response=await login(x);headers(response)
    claims=jwt.decode(response.json()['access_token'],settings.secret_key,algorithms=[settings.algorithm])
    credential={'Authorization':'Bearer '+create_access_token({**claims,'role':'admin','company_id':str(x.agency)})}
    profile=await x.client.get('/auth/me',headers=credential)
    assert profile.status_code==200 and profile.json()['role']=='supervisor' and profile.json()['company_id'] is None
    assert (await x.client.get('/api/v1/readiness',headers=credential)).status_code==403
    old={'Authorization':'Bearer '+create_access_token({'sub':str(x.user)})}
    assert (await x.client.get('/auth/me',headers=old)).status_code==401
