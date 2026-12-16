"""End-to-end signup and email change with a restricted API, worker, PostgreSQL and Mailpit."""
import asyncio
import os
from pathlib import Path
import socket

import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from main import app
from app.services.verification_worker import process_one
from app.core.turnstile import TurnstileVerifier
from app.core.turnstile_config import TurnstileSettings
from app.routers import auth
from test_support.captcha import CAPTCHA_TEST_SECRET
from test_verification_accounts_pg import environment, active, database, lifecycle, mail_session
from test_supervision_schema_pg import ROOT, RUNTIME


@pytest.mark.asyncio
async def test_compiled_frontend_and_mail_delivery(environment, monkeypatch):
    x = environment
    if os.environ.get('VERIFICATION_LIVE_TURNSTILE') == '1':
        verifier = TurnstileVerifier(TurnstileSettings(mode='local', secret_key=CAPTCHA_TEST_SECRET))
        monkeypatch.setitem(app.dependency_overrides, auth.get_turnstile_verifier, lambda: verifier)
        monkeypatch.delitem(app.dependency_overrides, auth.get_login_protection)
    for migration in ('025_workspace_elevation_outbox', '026_gtfs_trips_route_index',
                      '027_workspace_removal', '028_workspace_removal_api'):
        await x.c.execute((ROOT / 'db/migrations' / (migration + '.sql')).read_text())
    await x.c.execute(f'GRANT SELECT ON public.gtfs_routes TO {RUNTIME}')
    bundle = Path(os.environ['VERIFICATION_TEST_BUNDLE'])
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        origin = f'http://127.0.0.1:{sock.getsockname()[1]}'
        x.cfg.public_base_url = origin + '/elettra/'
        x.cfg.mail.host = '127.0.0.1'
        x.cfg.mail.port = int(os.environ['VERIFICATION_TEST_SMTP_PORT'])
        async def config(_request):
            return JSONResponse(dict(TURNSTILE_MODE='local', TURNSTILE_SITE_KEY='1x00000000000000000000AA',
                                     PERSONAL_WORKSPACES_ENABLED=True))
        site = Starlette(routes=[Route('/elettra/runtime-config.json', config),
            Mount('/elettra',app=StaticFiles(directory=bundle,html=True)), Mount('/',app=app)])
        server = uvicorn.Server(uvicorn.Config(site, lifespan='off', log_level='warning', access_log=False))
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        async def run_worker():
            async with mail_session(x.db,'worker') as (sessions,_):
                # Signup link, change link and confirmation notice to the previous address.
                for _ in range(3):
                    while not await process_one(sessions, x.cfg):
                        await asyncio.sleep(.2)
        worker = asyncio.create_task(run_worker())
        proc = None
        try:
            async with asyncio.timeout(110):
                while not server.started: await asyncio.sleep(.02)
                proc = await asyncio.create_subprocess_exec('node', str(Path(os.environ['VERIFICATION_FRONTEND_ROOT']) /
                    'test-support/verification-mail-smoke.mjs'), origin, str(x.agency), str(x.other_agency))
                assert await proc.wait() == 0
                await worker
                jobs = await x.c.fetch("""SELECT delivery_kind, state FROM public.email_verification_jobs
                    WHERE purpose='email_change' ORDER BY delivery_kind""")
                assert [tuple(row) for row in jobs] == [('email_changed_notice', 'sent'), ('verification_link', 'sent')]
                assert await x.c.fetchval("""SELECT count(*) FROM public.personal_workspaces w JOIN public.users u
                    ON u.id=w.owner_user_id WHERE u.email='journey+replacement@example.com'""") == 2
                assert await x.c.fetchval("""SELECT count(*) FROM public.audit_events e
                    JOIN public.users u ON u.id=e.owner_user_id WHERE u.email='journey+replacement@example.com'
                    AND e.action='account.created' AND e.actor_kind='anonymous' AND e.resource_agency_id=$1""", x.agency) == 1
        finally:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            server.should_exit = True
            await serving
