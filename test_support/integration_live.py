"""Disposable full-stack fixture and ASGI entry point; never imported by main.

Only the external CAPTCHA provider and breached-password service are offline.
Database access, startup checks, auth, permissions, sessions and audit are real.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from uuid import UUID, uuid4
from test_support.integration_guard import validate_context


RUN_ID = validate_context(os.environ, Path('/work/backend/.integration-run-id'))
DATABASE_URL = os.environ['DATABASE_URL'].replace('postgresql+asyncpg://', 'postgresql://', 1)
PASSWORD = 'Elettra-Unique_8Qz4!'
CANARY = 'private-integration-secret-must-be-redacted'


async def prepare():
    import asyncpg
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.core.auth import get_password_hash
    from app.services.supervisor_provisioning import activate_session_auth, set_supervisor_role

    c = await asyncpg.connect(DATABASE_URL)
    try:
        agencies = {name: uuid4() for name in ('alpha', 'beta')}
        for name, agency in agencies.items():
            await c.execute("INSERT INTO gtfs_agencies(id,gtfs_agency_id,agency_name,agency_url,agency_timezone) "
                            "VALUES($1,$2,$3,'https://example.invalid','Europe/Zurich')", agency, str(agency), 'Integration ' + name.title())
        users = {}
        identities = [('owner', 'analyst', 'alpha'), ('other', 'analyst', 'beta'),
                                  ('supervisor', 'analyst', 'alpha'), ('admin', 'admin', 'alpha'),
                                  ('viewer', 'viewer', 'alpha'), ('challenge', 'analyst', 'beta'),
                                  ('sessions', 'analyst', 'alpha')]
        if os.environ.get('ELETTRA_INTEGRATION_RECOVERY')=='1':
            identities += [(f'recovery_{role}_{surface}',role,'alpha' if role=='analyst' else None)
                for role in ('analyst','supervisor') for surface in ('desktop','mobile')]
        for name,role,agency in identities:
            uid, email = uuid4(), name + '@integration.example.com'
            async with c.transaction():
                await c.execute("INSERT INTO users(id,company_id,email,full_name,password_hash,role) VALUES($1,$2,$3,$4,$5,$6)",
                                uid, agencies[agency] if agency else None, email, 'Integration ' + name, get_password_hash(PASSWORD), role)
                if agency:
                    await c.execute("INSERT INTO personal_workspaces(owner_user_id,agency_id) VALUES($1,$2)", uid, agencies[agency])
            users[name] = dict(id=str(uid), email=email, password=PASSWORD, role=role, agency_id=str(agencies[agency]) if agency else None)
        owner = UUID(users['owner']['id'])
        ids = {name: uuid4() for name in ('model', 'bus', 'shift', 'stop', 'depot', 'route', 'trip', 'aux',
                                        'prediction', 'pending', 'optimization', 'analysis', 'event', 'deleted')}
        await c.execute("INSERT INTO buses_models(id,user_id,name,specs) VALUES($1,$2,'Integration saved model',$3)",
                        ids['model'], owner, json.dumps({'bus_length_m': 12, 'battery_capacity_kwh': 350, 'password_hash': CANARY,
                                                        'nested': {'apiKey': CANARY, 'capacity': 100}}))
        await c.execute("INSERT INTO buses(id,user_id,bus_model_id,name) VALUES($1,$2,$3,'Integration bus')", ids['bus'], owner, ids['model'])
        await c.execute("INSERT INTO shifts(id,bus_id,name,programme) VALUES($1,$2,'Integration block','{\"version\":1}')", ids['shift'], ids['bus'])
        calendar = await c.fetchval("INSERT INTO gtfs_calendar(service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date) "
                                    "VALUES('integration',1,1,1,1,1,1,1,'2026-01-01','2026-12-31') RETURNING id")
        await c.execute("INSERT INTO gtfs_routes(id,route_id,agency_id,route_short_name) VALUES($1,$2,$3,'Integration route')", ids['route'], str(ids['route']), agencies['alpha'])
        for kind, status in [('trip', 'gtfs'), ('aux', 'transfer')]:
            await c.execute("INSERT INTO gtfs_trips(id,route_id,service_id,gtfs_service_id,trip_id,status) VALUES($1,$2,$3,'integration',$4,$5)",
                            ids[kind], ids['route'], calendar, str(ids[kind]), status)
        await c.execute("INSERT INTO elevation_profile_jobs(trip_id,payload,output_object_name) VALUES($1,$2,$3)", ids['aux'],
                        json.dumps({'owner_user_id': str(owner), 'token': CANARY}), 'private/' + CANARY)
        await c.execute("INSERT INTO gtfs_stops(id,stop_id,stop_name,stop_lat,stop_lon) VALUES($1,$2,'Integration stop',46,8)", ids['stop'], str(ids['stop']))
        await c.execute("INSERT INTO depots(id,user_id,name,stop_id) VALUES($1,$2,'Integration depot',$3)", ids['depot'], owner, ids['stop'])
        await c.execute("INSERT INTO shifts_structures(shift_id,trip_id,sequence_number) VALUES($1,$2,1)", ids['shift'], ids['trip'])
        await c.execute("INSERT INTO gtfs_stops_times(trip_id,stop_id,stop_sequence,departure_time) VALUES($1,$2,1,'08:00:00')", ids['trip'], ids['stop'])
        await c.execute("INSERT INTO prediction_runs(id,user_id,shift_id,bus_model_id,model_name,external_temp_celsius,status,agency_id_at_creation,agency_name_at_creation,"
                        "started_at,completed_at,summary) VALUES($1,$2,$3,$4,'integration-saved-model',20,'completed',$5,'Integration Alpha',"
                        "clock_timestamp()-interval '25 minutes',clock_timestamp()-interval '20 minutes',$6)",
                        ids['prediction'], owner, ids['shift'], ids['model'], agencies['alpha'], json.dumps({'energy_kwh': 100, 'error': CANARY,
                        'download': 'https://private.invalid?token=' + CANARY, 'samples': list(range(45))}))
        await c.execute("INSERT INTO prediction_runs(id,user_id,shift_id,bus_model_id,model_name,external_temp_celsius,status) "
                        "VALUES($1,$2,$3,$4,'integration-pending-model',20,'pending')", ids['pending'], owner, ids['shift'], ids['model'])
        await c.execute("INSERT INTO optimization_runs(id,user_id,mode,input_params,status) VALUES($1,$2,'battery_only',$3,'completed')", ids['optimization'], owner,
                        json.dumps({'shift_ids': [str(ids['shift'])], 'prediction_run_ids': [str(ids['prediction'])], 'min_soc': .2, 'secret': CANARY}))
        await c.execute("INSERT INTO yearly_analysis(id,name,optimization_run_id,features) VALUES($1,'Integration annual',$2,$3)", ids['analysis'], ids['optimization'],
                        json.dumps({'_owner_user_id': str(owner), 'assumptions': {'life_years': 10}, 'results': {'energy': 100}, 'password': CANARY}))
        await c.execute("UPDATE prediction_runs SET yearly_analysis_id=$1 WHERE id=$2", ids['analysis'], ids['prediction'])
        await c.execute("INSERT INTO audit_events(id,category,action,outcome,actor_kind,owner_user_id,resource_agency_id,resource_agency_name,resource_type,resource_id,metadata,deduplication_key) "
                        "VALUES($1,'activity','work.deleted','succeeded','system',$2,$3,'Integration Alpha','bus_model',$4,$5,'integration-deleted-event')",
                        ids['event'], owner, agencies['alpha'], ids['deleted'], json.dumps({'password_hash': CANARY}))
        await c.execute("CREATE ROLE elettra_live_runtime LOGIN PASSWORD 'integration-runtime-password'; GRANT elettra_audit_writer TO elettra_live_runtime")
        # Preserve the append-only audit/session/state grants from migration 013.
        tables = await c.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename NOT IN ('audit_events','auth_sessions','supervision_state','supervision_agency_provenance','password_recovery_jobs','password_reset_tokens','workspace_account_security')")
        for row in tables:
            await c.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON public."{row[0]}" TO elettra_live_runtime')
        await c.execute('GRANT elettra_recovery_api TO elettra_live_runtime')
        if os.environ.get('ELETTRA_INTEGRATION_RECOVERY')=='1':
            await c.execute("CREATE ROLE elettra_live_recovery_worker LOGIN PASSWORD 'integration-worker-password'; GRANT elettra_recovery_worker TO elettra_live_recovery_worker")
            for name,user in users.items():
                if name.startswith('recovery_'):
                    await c.execute("INSERT INTO buses_models(user_id,name,specs) VALUES($1,'Recovery preserved model',$2)",UUID(user['id']),json.dumps({'battery':350,'nested':[1,None,True]}))
        await c.execute('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO elettra_live_runtime')
        engine = create_async_engine(DATABASE_URL.replace('postgresql://', 'postgresql+asyncpg://', 1))
        try:
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            await activate_session_auth(sessions)
            # Saved legacy work exists before promotion; the real operator
            # captures its agency without changing the saved analysis payload.
            ids['supervisor_analysis'] = uuid4()
            await c.execute("INSERT INTO yearly_analysis(id,name,features) VALUES($1,'Supervisor historical annual',$2)",
                ids['supervisor_analysis'], json.dumps({'_owner_user_id': users['supervisor']['id'],
                    'legacy_parameters': {'original': [1, None, 'retained']}, 'results': {'energy': 42}}))
            await set_supervisor_role(sessions, user_id=UUID(users['supervisor']['id']), role='supervisor',
                                      reason='Disposable global UI integration fixture')
            users['supervisor'].update(role='supervisor', agency_id=None)
        finally:
            await engine.dispose()
        fixture = dict(run_id=RUN_ID, users=users, agencies={k: str(v) for k, v in agencies.items()}, ids={k: str(v) for k, v in ids.items()}, canary=CANARY)
        Path('/work/backend/integration-fixture.json').write_text(json.dumps(fixture, indent=2) + '\n')
    finally:
        await c.close()


if __name__ == '__main__':
    asyncio.run(prepare())
else:
    from main import app
    from app.routers import auth,password_recovery
    import app.schemas.auth as password_policies
    from test_support.captcha import offline_turnstile_verifier

    # Boundary-only doubles: the production verifier still parses/validates the
    # provider response and login protection still uses durable SQL counters.
    app.dependency_overrides[auth.get_turnstile_verifier] = offline_turnstile_verifier
    async def offline_breach_check(password):
        return None
    auth.validate_password_breach = offline_breach_check
    password_policies.validate_password_breach = offline_breach_check
    app.dependency_overrides[password_recovery.get_recovery_captcha] = offline_turnstile_verifier

    @app.get('/api/v1/__integration__/identity', include_in_schema=False)
    async def integration_identity():
        return {'run_id': RUN_ID, 'disposable': True, 'external_services': 'offline'}
