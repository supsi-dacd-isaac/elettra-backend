"""Activate session-bound authentication once, using operator credentials."""

import argparse
import asyncio
import json
import os
import sys

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.supervisor_provisioning import ProvisioningError, activate_session_auth


async def run():
    raw = os.getenv('SUPERVISION_OPERATOR_DATABASE_URL')
    if not raw:
        raise ProvisioningError('Set SUPERVISION_OPERATOR_DATABASE_URL explicitly.')
    url = make_url(raw)
    if url.drivername not in {'postgresql', 'postgresql+asyncpg'}:
        raise ProvisioningError('Operator credentials must target PostgreSQL.')
    engine = create_async_engine(url.set(drivername='postgresql+asyncpg'), echo=False)
    try:
        return await activate_session_auth(async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        activated = asyncio.run(run())
    except ProvisioningError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception:
        print('Activation was not acknowledged; inspect stored activation state before retrying.', file=sys.stderr)
        return 1
    print(json.dumps({'activated_at': activated.isoformat()}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
