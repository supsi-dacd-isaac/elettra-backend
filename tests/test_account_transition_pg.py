import asyncpg
import pytest
from app.core.workspaces import validate_account_transition
from test_workspace_api_pg import active, lifecycle, database, ROOT, RUNTIME
from test_auth_sessions_pg import login

MIGRATION = ROOT/'db/migrations/023_workspace_account_transition.sql'


@pytest.mark.asyncio
async def test_cutover_preserves_work_and_sessions_and_blocks_unsafe_rollback(active):
    x = active
    bus = await x.c.fetchval("INSERT INTO public.buses(name,user_id) VALUES('Historic bus',$1) RETURNING id",x.user)
    before = await x.c.fetchrow('SELECT id,email,password_hash,role,company_id FROM public.users WHERE id=$1',x.user)
    await x.c.execute(MIGRATION.read_text())
    await x.c.execute(MIGRATION.read_text())
    assert before == await x.c.fetchrow('SELECT id,email,password_hash,role,company_id FROM public.users WHERE id=$1',x.user)
    assert await x.c.fetchval('SELECT user_id FROM public.buses WHERE id=$1',bus) == x.user
    assert await x.c.fetchval('SELECT state FROM public.email_verification_accounts WHERE user_id=$1',x.other_user) == 'legacy_active'
    await x.c.execute(f'GRANT elettra_verification_api TO {RUNTIME}')
    assert (await x.client.get('/auth/me',headers=x.auth)).status_code == 200
    assert await login(x)
    second = await x.client.post('/api/v1/workspaces',headers=x.auth,json={'agency_id':str(x.other_agency)})
    assert second.status_code == 200
    with pytest.raises((asyncpg.ForeignKeyViolationError, asyncpg.RestrictViolationError)):
        await x.c.execute('DELETE FROM public.gtfs_agencies WHERE id=$1',x.agency)
    async with x.db.sessions() as db:
        await validate_account_transition(db,enabled=True)
        with pytest.raises(RuntimeError,match='workspace-aware'):
            await validate_account_transition(db,enabled=False)
    assert await x.c.fetchval('SELECT count(*) FROM public.personal_workspaces WHERE owner_user_id=$1',x.user) == 2


@pytest.mark.asyncio
async def test_incomplete_backfill_refuses_cutover_without_mutation(active):
    x = active
    await x.c.execute('DELETE FROM public.personal_workspaces WHERE id=$1',x.foreign)
    with pytest.raises(asyncpg.RaiseError,match='Initial workspaces missing'):
        await x.c.execute(MIGRATION.read_text())
    await x.c.execute('ROLLBACK')
    assert await x.c.fetchval("""SELECT count(*) FROM pg_constraint WHERE conname='users_gtfs_agencies_id_fkey'""") == 1
    assert not await x.c.fetchval('SELECT state FROM public.email_verification_accounts WHERE user_id=$1',x.other_user)
