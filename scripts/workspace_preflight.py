"""Read-only migration assessment. Explicit source credentials stay in the environment."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

import asyncpg

from app.services.workspace_preflight import PreflightIncomplete, collect


def source_dsn(variable='WORKSPACE_PREFLIGHT_DATABASE_URL'):
    raw = os.environ.get(variable)
    try:
        parsed = urlsplit(raw or '')
        if parsed.scheme not in {'postgresql','postgresql+asyncpg'} or not parsed.hostname or not parsed.path.strip('/') or parsed.query or parsed.fragment:
            raise ValueError()
        parsed.port
    except ValueError:
        raise PreflightIncomplete() from None
    return raw.replace('postgresql+asyncpg://','postgresql://',1)


def write_private_report(path, report):
    path=Path(path).expanduser()
    parent=path.parent.resolve(strict=True)
    if any((p/'.git').exists() for p in (parent,*parent.parents)):
        raise PreflightIncomplete()
    target=parent/path.name
    flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0)
    fd=os.open(target,flags,0o600)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(report,stream,sort_keys=True,indent=2)
            stream.write('\n')
    except BaseException:
        target.unlink(missing_ok=True)
        raise


async def run(args):
    async with asyncio.timeout(args.timeout_seconds):
        connection=await asyncpg.connect(source_dsn(),timeout=5,command_timeout=args.statement_seconds,
            server_settings={'application_name':'workspace-preflight','default_transaction_read_only':'on',
                             'search_path':'pg_catalog','lock_timeout':'1000',
                             'statement_timeout':str(args.statement_seconds*1000)})
        try:
            async with connection.transaction(isolation='repeatable_read',readonly=True):
                summary, private=await collect(connection,max_resources=args.max_resources,max_rows=args.max_rows)
        finally:
            await connection.close(timeout=5)
    if args.private_report:
        write_private_report(args.private_report,private)
    print(json.dumps(summary,sort_keys=True))
    return 0


def bounded(lower,upper):
    def parse(raw):
        value=int(raw)
        if not lower<=value<=upper:raise argparse.ArgumentTypeError(f'Expected {lower}..{upper}')
        return value
    return parse


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-report',help='Create a new mode-0600 operator file outside Git; never overwrite')
    parser.add_argument('--max-resources',type=bounded(1,1_000_000),default=250_000)
    parser.add_argument('--max-rows',type=bounded(1,5_000_000),default=1_000_000)
    parser.add_argument('--statement-seconds',type=bounded(1,30),default=10)
    parser.add_argument('--timeout-seconds',type=bounded(1,300),default=120)
    args=parser.parse_args(argv)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130
    except Exception:
        # No exception repr, SQL, connection identity, report path or parameters.
        print(json.dumps({'complete':False,'migration_ready':False,'code':'workspace_preflight_incomplete'}),file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
