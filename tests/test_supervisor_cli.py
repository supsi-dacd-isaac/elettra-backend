"""CLI argument/configuration checks; never open a database connection."""

import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest


ROOT = Path(__file__).resolve().parents[1]


def command(extra=(), *, dsn=None):
    env = os.environ.copy()
    env.pop('SUPERVISION_OPERATOR_DATABASE_URL', None)
    if dsn is not None:
        env['SUPERVISION_OPERATOR_DATABASE_URL'] = dsn
    return subprocess.run([sys.executable, '-m', 'scripts.manage_supervisor', *extra], cwd=ROOT,
                          env=env, capture_output=True, text=True, timeout=20)


def test_help_does_not_require_database_credentials():
    result = command(['--help'])
    assert result.returncode == 0
    assert '--user-id' in result.stdout and '--reason' in result.stdout


def test_command_never_falls_back_to_application_database_settings():
    result = command(['--user-id', str(uuid4()), '--role', 'supervisor', '--reason', 'Reviewed oversight'])
    assert result.returncode == 2
    assert 'SUPERVISION_OPERATOR_DATABASE_URL' in result.stderr
    assert not result.stdout


@pytest.mark.parametrize('args', [[], ['--user-id', 'not-a-uuid', '--role', 'supervisor', '--reason', 'Reason'],
                                 ['--user-id', str(uuid4()), '--role', 'supervisor']])
def test_target_and_reason_are_required_before_connecting(args):
    assert command(args).returncode == 2


def test_driver_errors_do_not_echo_credentials_or_reason():
    # Invalid URL syntax fails locally, before any network connection.
    result = command(['--user-id', str(uuid4()), '--role', 'supervisor', '--reason', 'private-reason-canary'],
                     dsn='postgresql://private-login:private-password-canary@[')
    assert result.returncode == 1
    assert 'private-password-canary' not in result.stdout + result.stderr
    assert 'private-login' not in result.stdout + result.stderr
    assert 'private-reason-canary' not in result.stdout + result.stderr
