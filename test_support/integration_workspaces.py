"""Synthetic workspace-removal fixture for the owned disposable live stack."""
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import asyncpg
from test_support.integration_guard import validate_context

RUN_ID = validate_context(os.environ, Path('/work/backend/.integration-run-id'))
PASSWORD = 'Integration-Unique_8Qz4!'


async def prepare():
    from app.core.auth import get_password_hash
    c = await asyncpg.connect(os.environ['DATABASE_URL'].replace('postgresql+asyncpg://', 'postgresql://', 1))
    try:
        agencies = {name: uuid4() for name in ('alpha', 'beta', 'gamma')}
        users, ids = {}, {}
        async with c.transaction():
            for name, agency in agencies.items():
                await c.execute("INSERT INTO public.gtfs_agencies(id,gtfs_agency_id,agency_name,agency_url,agency_timezone) "
                    "VALUES($1,$2,$3,'https://example.invalid','Europe/Zurich')", agency, str(agency), 'Integration ' + name.title())
            for surface in ('desktop', 'mobile'):
                uid, email = uuid4(), surface + '@integration.example.com'
                await c.execute("INSERT INTO public.users(id,company_id,email,full_name,password_hash,role) "
                    "VALUES($1,$2,$3,$4,$5,'analyst')", uid, agencies['alpha'], email, 'Integration ' + surface, get_password_hash(PASSWORD))
                await c.execute("INSERT INTO public.email_verification_accounts(user_id,email,state,verified_at) "
                    "VALUES($1,$2,'verified_active',statement_timestamp())", uid, email)
                for name, agency in agencies.items():
                    ids[surface + '_' + name] = await c.fetchval("INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2) RETURNING id", uid, agency)
                await c.execute("INSERT INTO public.personal_workspace_preferences(user_id,workspace_id) VALUES($1,$2)", uid, ids[surface + '_beta'])
                await c.execute("SELECT set_config('elettra.workspace_id',$1,true),set_config('elettra.workspace_owner',$2,true),set_config('elettra.workspace_agency',$3,true)", str(ids[surface + '_beta']), str(uid), str(agencies['beta']))
                await c.execute("INSERT INTO public.buses_models(user_id,name,specs,personal_workspace_id) VALUES($1,'Preserved Beta model','{}',$2)", uid, ids[surface + '_beta'])
                users[surface] = dict(id=str(uid), email=email, password=PASSWORD, role='analyst', agency_id=str(agencies['alpha']))
        await c.execute("CREATE ROLE elettra_live_runtime LOGIN PASSWORD 'integration-runtime-password'; "
            "GRANT elettra_audit_writer,elettra_workspace_api,elettra_recovery_api,elettra_verification_api TO elettra_live_runtime; "
            "GRANT SELECT,INSERT,UPDATE,DELETE ON public.users,public.auth_attempt_counters TO elettra_live_runtime; "
            "GRANT SELECT ON public.gtfs_agencies,public.email_verification_accounts TO elettra_live_runtime")
        tables = await c.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public'")
        for row in tables:
            name = row['tablename']
            if not name.startswith(('workspace_', 'personal_', 'password_', 'email_', 'supervision_', 'audit_', 'auth_sessions')):
                await c.execute(f'GRANT SELECT ON public."{name}" TO elettra_live_runtime')
        await c.execute("GRANT UPDATE ON public.prediction_runs,public.optimization_runs TO elettra_live_runtime")
        await c.execute("UPDATE public.supervision_state SET activated_at=clock_timestamp()")
        fixture = dict(run_id=RUN_ID, users=users, agencies={k:str(v) for k,v in agencies.items()}, ids={k:str(v) for k,v in ids.items()})
        Path('/work/backend/integration-fixture.json').write_text(json.dumps(fixture) + '\n')
    finally:
        await c.close()


if __name__ == '__main__':
    asyncio.run(prepare())
else:
    from main import app

    @app.get('/api/v1/__integration__/identity', include_in_schema=False)
    async def integration_identity():
        return {'run_id': RUN_ID, 'disposable': True, 'external_services': 'offline'}
