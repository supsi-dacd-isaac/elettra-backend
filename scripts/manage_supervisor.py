"""Assign/remove an application supervisor using explicit operator credentials."""

import argparse
import asyncio
from dataclasses import asdict
import json
import os
import sys
from uuid import UUID

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.supervision_definitions import STORED_ROLES
from app.services.supervisor_provisioning import ProvisioningError, set_supervisor_role


async def run(args):
    raw_url = os.getenv('SUPERVISION_OPERATOR_DATABASE_URL')
    if not raw_url:
        raise ProvisioningError('Set SUPERVISION_OPERATOR_DATABASE_URL explicitly; application configuration is not used.')
    url = make_url(raw_url)
    if url.drivername not in {'postgresql', 'postgresql+asyncpg'}:
        raise ProvisioningError('Operator credentials must target PostgreSQL.')
    engine = create_async_engine(url.set(drivername='postgresql+asyncpg'), echo=False)
    try:
        return await set_supervisor_role(async_sessionmaker(engine, expire_on_commit=False),
                                         user_id=args.user_id, role=args.role, reason=args.reason)
    finally:
        await engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-id', type=UUID, required=True)
    parser.add_argument('--role', choices=STORED_ROLES, required=True)
    parser.add_argument('--reason', required=True, help='Stored in the audit register (1–300 printable characters).')
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(run(args))
    except ProvisioningError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception:
        # Never echo a driver exception, connection string, SQL parameter or DSN.
        print('Supervisor change failed; the transaction was not acknowledged. Check using operator credentials before retrying.', file=sys.stderr)
        return 1
    print(json.dumps(asdict(result), default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
