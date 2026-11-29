"""Assign/remove an application supervisor using explicit operator credentials."""

import argparse
import asyncio
from dataclasses import asdict
import json
import getpass
import stat
import os
import sys
from uuid import UUID

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.supervision_definitions import STORED_ROLES
from app.services.supervisor_provisioning import ProvisioningError, create_supervisor, set_supervisor_role


def read_password(path):
    """Read a private regular file without following links or echoing contents."""
    if path is None:
        if not sys.stdin.isatty():
            raise ProvisioningError('Creation requires a private --password-file or an interactive terminal.')
        value = getpass.getpass('New supervisor password: ')
        if value != getpass.getpass('Repeat password: '):
            raise ProvisioningError('Passwords do not match.')
        return value
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError()
            raw = handle.read(1025)
            if len(raw) > 1024:
                raise ValueError()
        return raw.decode('utf-8').removesuffix('\n').removesuffix('\r')
    except (OSError, ValueError):
        raise ProvisioningError('Password input must be an owned private regular file (mode 0600 or stricter).') from None


async def run(args):
    raw_url = os.getenv('SUPERVISION_OPERATOR_DATABASE_URL')
    if not raw_url:
        raise ProvisioningError('Set SUPERVISION_OPERATOR_DATABASE_URL explicitly; application configuration is not used.')
    url = make_url(raw_url)
    if url.drivername not in {'postgresql', 'postgresql+asyncpg'}:
        raise ProvisioningError('Operator credentials must target PostgreSQL.')
    password = read_password(args.password_file) if args.create else None
    engine = create_async_engine(url.set(drivername='postgresql+asyncpg'), echo=False)
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        if args.create:
            return await create_supervisor(sessions, email=args.email, full_name=args.full_name,
                                           password=password, reason=args.reason)
        return await set_supervisor_role(sessions, user_id=args.user_id, role=args.role,
                                         agency_id=args.agency_id, reason=args.reason)
    finally:
        await engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--user-id', type=UUID)
    target.add_argument('--create', action='store_true', help='Create a new global supervisor; never reset an existing account.')
    parser.add_argument('--email')
    parser.add_argument('--full-name')
    parser.add_argument('--password-file', help='Owned private UTF-8 file; omit for a hidden interactive prompt.')
    parser.add_argument('--agency-id', type=UUID, help='Required explicit destination agency when removing supervisor access.')
    parser.add_argument('--role', choices=STORED_ROLES, required=True)
    parser.add_argument('--reason', required=True, help='Stored in the audit register (1–300 printable characters).')
    args = parser.parse_args(argv)
    if args.create:
        if args.role != 'supervisor' or not args.email or not args.full_name or args.agency_id:
            parser.error('--create requires --role supervisor, --email and --full-name, without --agency-id.')
    elif any(value is not None for value in (args.email, args.full_name, args.password_file)):
        parser.error('Identity/password arguments are accepted only with --create.')
    if args.role == 'supervisor' and args.agency_id:
        parser.error('A global supervisor cannot have --agency-id.')
    if not args.create and args.role != 'supervisor' and not args.agency_id:
        parser.error('Removing supervisor access requires an explicit --agency-id.')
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
