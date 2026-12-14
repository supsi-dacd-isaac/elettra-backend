"""Run the recovery mail worker with explicit restricted credentials."""
import argparse
import asyncio
import json
import logging
import os

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker,create_async_engine
from app.core.password_recovery_storage import validate_password_recovery_storage


async def run(args):
    from app.core.config import get_settings
    from app.core.password_recovery_config import validate_recovery_secrets
    from app.services.recovery_worker import process_one, cleanup
    maintenance=args.cleanup or args.status
    name = 'PASSWORD_RECOVERY_MAINTENANCE_DATABASE_URL' if maintenance else 'PASSWORD_RECOVERY_WORKER_DATABASE_URL'
    raw = os.environ.get(name)
    if not raw or not os.environ.get('ELETTRA_CONFIG_FILE'):
        raise RuntimeError('Configure explicit recovery service database credentials and ELETTRA_CONFIG_FILE')
    settings = get_settings(strict_file=True)
    validate_recovery_secrets(settings)
    if not maintenance and not settings.password_recovery.enabled:
        raise RuntimeError('Password recovery is disabled')
    if not maintenance:
        from app.core.deployment import release_checks_enabled, validate_deployment_environment
        if release_checks_enabled(settings.password_recovery.mode):
            validate_deployment_environment("worker")
        settings.password_recovery.validate_mail()
    url=make_url(raw)
    if url.drivername not in {'postgresql','postgresql+asyncpg'}:
        raise RuntimeError('Recovery services require PostgreSQL')
    engine=create_async_engine(url.set(drivername='postgresql+asyncpg'),echo=False,pool_size=1,max_overflow=0,connect_args={'timeout':5})
    sessions=async_sessionmaker(engine,expire_on_commit=False)
    try:
        async with sessions() as db:
            await validate_password_recovery_storage(db,principal='maintainer' if maintenance else 'worker')
        if args.status:
            from app.services.recovery_worker import status
            print(json.dumps(await status(sessions)));return
        if args.cleanup:
            print(json.dumps(await cleanup(sessions,apply=args.apply,batch_size=args.batch_size)));return
        while True:
            handled=await process_one(sessions,settings.password_recovery)
            if args.once:return
            if not handled:await asyncio.sleep(1)
    finally:await engine.dispose()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--once',action='store_true')
    modes.add_argument('--cleanup',action='store_true')
    modes.add_argument('--status',action='store_true')
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--batch-size',type=int,default=100)
    args=parser.parse_args(argv)
    if args.apply and not args.cleanup:
        parser.error('--apply requires --cleanup')
    try:asyncio.run(run(args))
    except KeyboardInterrupt:return 130
    except Exception:
        logging.error('Recovery service failed; verify configuration, storage, keys and restricted grants')
        return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
