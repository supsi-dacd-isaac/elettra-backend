"""Verification mail/cleanup service with explicit restricted credentials."""
import argparse
import asyncio
import json
import logging
import os

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.core.email_verification_storage import validate_email_verification_storage


async def run(args):
    from app.core.config import get_settings
    from app.core.email_verification_config import validate_verification_secrets
    from app.services.verification_worker import process_one, cleanup, status

    maintenance = args.cleanup or args.status
    name = 'EMAIL_VERIFICATION_MAINTENANCE_DATABASE_URL' if maintenance else 'EMAIL_VERIFICATION_WORKER_DATABASE_URL'
    raw = os.environ.get(name)
    if not raw or not os.environ.get('ELETTRA_CONFIG_FILE'):
        raise RuntimeError('Configure explicit verification service credentials and ELETTRA_CONFIG_FILE')
    root = get_settings(strict_file=True)
    validate_verification_secrets(root)
    if not maintenance and not root.email_verification.enabled:
        raise RuntimeError('Email verification mail is disabled')
    url = make_url(raw)
    if url.drivername not in {'postgresql', 'postgresql+asyncpg'}:
        raise RuntimeError('Verification services require PostgreSQL')
    engine = create_async_engine(url.set(drivername='postgresql+asyncpg'), echo=False, pool_size=1, max_overflow=0, connect_args={'timeout': 5})
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            await validate_email_verification_storage(db, principal='maintainer' if maintenance else 'worker')
        if args.status:
            print(json.dumps(await status(sessions)))
            return
        if args.cleanup:
            print(json.dumps(await cleanup(sessions, apply=args.apply, batch_size=args.batch_size)))
            return
        while True:
            handled = await process_one(sessions, root.email_verification)
            if args.once:
                return
            if not handled:
                await asyncio.sleep(1)
    finally:
        await engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--once', action='store_true')
    modes.add_argument('--cleanup', action='store_true')
    modes.add_argument('--status', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--batch-size', type=int, default=100)
    args = parser.parse_args(argv)
    if args.apply and not args.cleanup:
        parser.error('--apply requires --cleanup')
    if not 1 <= args.batch_size <= 500:
        parser.error('--batch-size must be between 1 and 500')
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130
    except Exception:
        logging.error('Verification service failed; verify configuration, storage, keys and restricted grants')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
