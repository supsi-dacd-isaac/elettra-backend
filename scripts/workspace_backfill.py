"""Preview or apply the initial personal-workspace backfill on an explicit offline database."""
import argparse
import asyncio
import json
import sys

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.services.workspace_backfill import BackfillBlocked, checkpoint
from scripts.workspace_preflight import bounded, source_dsn


async def run(args):
    dsn = source_dsn('WORKSPACE_BACKFILL_DATABASE_URL').replace('postgresql://', 'postgresql+asyncpg://', 1)
    engine = create_async_engine(dsn, poolclass=NullPool, hide_parameters=True, connect_args={
        'timeout': 5, 'command_timeout': args.statement_seconds,
        'server_settings': {'application_name': 'workspace-backfill', 'lock_timeout': '1000',
                            'statement_timeout': str(args.statement_seconds * 1000)}})
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    written = 0
    try:
        async with asyncio.timeout(args.timeout_seconds):
            while True:
                result = await checkpoint(sessions, apply=args.apply, owners_per_batch=args.owners_per_batch,
                                          max_rows=args.max_rows, max_resources=args.max_resources)
                written += result.pop('recorded_this_batch')
                if not args.apply or result['pending_decisions'] == 0:
                    return dict(result, recorded_this_run=written)
    finally:
        await engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Commit decisions in resumable owner batches')
    parser.add_argument('--owners-per-batch', type=bounded(1, 1000), default=50)
    parser.add_argument('--max-resources', type=bounded(1, 1_000_000), default=250_000)
    parser.add_argument('--max-rows', type=bounded(1, 5_000_000), default=1_000_000)
    parser.add_argument('--statement-seconds', type=bounded(1, 300), default=30)
    parser.add_argument('--timeout-seconds', type=bounded(1, 3600), default=300)
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        code = str(exc) if isinstance(exc, BackfillBlocked) else 'workspace_backfill_incomplete'
        print(json.dumps({'complete': False, 'code': code}), file=sys.stderr)
        return 1
    print(json.dumps(dict(result, complete=True), sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
