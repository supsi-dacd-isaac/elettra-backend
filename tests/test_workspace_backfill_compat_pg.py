"""Exercise the single-company HTTP interface before and after a separate backfill process.

This file can also run from a frozen pre-workspace backend checkout. Only the
migration SQL and operator CLI come from WORKSPACE_BACKFILL_TOOL_ROOT then.
"""
import asyncio
import os
from pathlib import Path
import sys

import asyncpg
import pytest

from app.core.supervision_schema import validate_supervision_schema
from test_auth_sessions_pg import headers, lifecycle, login
from test_supervision_schema_pg import database, disposable_dsn, RUNTIME, seed_owner


@pytest.mark.asyncio
async def test_single_company_client_and_session_survive_population(lifecycle):
    x = lifecycle
    root = Path(os.environ.get('WORKSPACE_BACKFILL_TOOL_ROOT', Path(__file__).resolve().parents[1]))
    target = disposable_dsn(os.environ['SUPERVISION_TEST_DATABASE_URL'])
    await x.c.execute((root / 'db/migrations/017_password_recovery.sql').read_text())
    await x.c.execute(f'GRANT UPDATE ON public.buses_models TO {RUNTIME}')
    _, second = await seed_owner(x.c)
    await x.c.execute('UPDATE public.users SET company_id=$1 WHERE id=$2', x.agency, second)
    async def model(user):
        return await x.c.fetchval("INSERT INTO public.buses_models(name,user_id) VALUES('Original',$1) RETURNING id", user)
    own, foreign = await model(x.user), await model(second)
    legacy_bus = await x.c.fetchval("""INSERT INTO public.buses(name,user_id,bus_model_id)
        VALUES('Legacy bus',$1,$2) RETURNING id""", x.user, foreign)
    bus_path = f'/api/v1/user/buses/{legacy_bus}'
    path = '/api/v1/user/bus-models/'
    credential = headers(await login(x))
    me = (await x.client.get('/auth/me', headers=credential)).json()
    original = await x.client.get(path + str(own), headers=credential)
    assert original.status_code == 200
    assert (await x.client.get(path + str(foreign), headers=credential)).status_code == 404
    legacy_response = await x.client.get(bus_path, headers=credential)
    assert legacy_response.status_code == 200
    recovery_gen = await x.c.fetchval('SELECT password_recovery_generation FROM public.users WHERE id=$1', x.user)
    for migration in ('018_email_verification.sql','019_personal_workspaces.sql','020_workspace_backfill_decisions.sql',
                      '021_workspace_operations.sql','022_workspace_simulations.sql'):
        await x.c.execute((root / 'db/migrations' / migration).read_text())

    async def apply():
        process = await asyncio.create_subprocess_exec(
            sys.executable, '-m', 'scripts.workspace_backfill', '--apply',
            cwd=root, env={**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, (str(root), os.getenv('PYTHONPATH')))),
                           'WORKSPACE_BACKFILL_DATABASE_URL': target},
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, diagnostic = await process.communicate()
        assert process.returncode == 0, diagnostic.decode()

    await apply()
    async with x.db.sessions() as session:
        await validate_supervision_schema(session)
    assert (await x.client.get('/auth/me', headers=credential)).json() == me
    assert (await x.client.get(path + str(own), headers=credential)).json() == original.json()
    assert (await x.client.get(path + str(foreign), headers=credential)).status_code == 404
    assert (await x.client.get(bus_path, headers=credential)).json() == legacy_response.json()
    assert await x.c.fetchval("""SELECT disposition FROM public.workspace_backfill_decisions
        WHERE subject_kind='bus' AND subject_id=$1""", legacy_bus) == 'preserved_unassigned'
    changed = await x.client.put(path + str(own), headers=credential, json={'name':'Legacy client edit'})
    assert changed.status_code == 200 and changed.json()['name'] == 'Legacy client edit'
    attempted = await x.client.put(path + str(foreign), headers=credential, json={'name':'Foreign edit'})
    assert attempted.status_code == 404
    assert await x.c.fetchval('SELECT name FROM public.buses_models WHERE id=$1', foreign) == 'Original'
    assert await x.c.fetchval('SELECT password_recovery_generation FROM public.users WHERE id=$1', x.user) == recovery_gen
    # Existing credentials still start a new session. New legacy writes can be inventoried.
    headers(await login(x))
    new = await x.c.fetchval("INSERT INTO public.buses_models(name,user_id) VALUES('Created later',$1) RETURNING id", x.user)
    await apply()
    mapped = await x.c.fetchval("SELECT workspace_id FROM public.workspace_resource_links WHERE resource_kind='model' AND resource_id=$1", new)
    assert mapped == await x.c.fetchval('SELECT id FROM public.personal_workspaces WHERE owner_user_id=$1', x.user)
    async with x.db.sessions() as session:
        from sqlalchemy import text
        from sqlalchemy.exc import DBAPIError
        with pytest.raises(DBAPIError) as failure:
            await session.execute(text('SELECT subject_id FROM public.workspace_backfill_decisions'))
        assert failure.value.orig.sqlstate == asyncpg.InsufficientPrivilegeError.sqlstate
