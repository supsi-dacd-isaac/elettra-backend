"""Preview/apply bounded audit retention with explicit maintenance credentials."""
import argparse
import asyncio
import json
import logging
import os
import sys

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.supervision_cleanup import CleanupError, CleanupOptions, cleanup_supervision


async def run(args):
    options = CleanupOptions(apply=args.apply, batch_size=args.batch_size, max_batches=args.max_batches)
    raw = os.getenv('SUPERVISION_MAINTENANCE_DATABASE_URL')
    if not raw:
        raise CleanupError('Set SUPERVISION_MAINTENANCE_DATABASE_URL explicitly; application/operator credentials are not used.')
    if not os.getenv('ELETTRA_CONFIG_FILE'):
        raise CleanupError('Set ELETTRA_CONFIG_FILE to the same policy configuration used by the API.')
    url = make_url(raw)
    if url.drivername not in {'postgresql', 'postgresql+asyncpg'}:
        raise CleanupError('Maintenance credentials must target PostgreSQL.')
    # Loading policy does not import app.database or create an application engine.
    from app.core.config import get_settings
    config_logger = logging.getLogger('app.core.config')
    was_disabled = config_logger.disabled
    config_logger.disabled = True  # Malformed YAML errors can include source lines.
    try:
        policy = get_settings(strict_file=True).supervision
    finally:
        config_logger.disabled = was_disabled
    engine = create_async_engine(url.set(drivername='postgresql+asyncpg'), echo=False,
                                 pool_size=1, max_overflow=0, connect_args={'timeout': 5})
    try:
        return await cleanup_supervision(async_sessionmaker(engine, expire_on_commit=False), policy, options)
    finally:
        await engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Delete eligible rows; the default is a bounded read-only preview.')
    parser.add_argument('--batch-size', type=int, default=1000, help='Maximum rows per source per transaction (1–5000).')
    parser.add_argument('--max-batches', type=int, default=10, help='Maximum transactions with --apply (1–100); preview always examines one batch.')
    args = parser.parse_args(argv)
    try:
        report = asyncio.run(run(args))
    except CleanupError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception:
        # A connection failure during commit may leave an acknowledged earlier
        # batch committed. Repeating retention deletes is safe; never claim an
        # all-or-nothing run or echo DSNs/SQL/parameters from driver exceptions.
        print('Cleanup was not fully acknowledged; earlier batches may have committed. Inspect maintenance logs and rerun safely.', file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
