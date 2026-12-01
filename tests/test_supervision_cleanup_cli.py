"""CLI boundaries and sanitization, without opening a database connection."""
import os
from pathlib import Path
import subprocess
import sys

import pytest
from app.services.supervision_cleanup import CleanupError, CleanupOptions

ROOT = Path(__file__).resolve().parents[1]


def command(args=(), *, dsn=None, config=None):
    env = os.environ.copy()
    env.pop('SUPERVISION_MAINTENANCE_DATABASE_URL', None)
    env.pop('ELETTRA_CONFIG_FILE', None)
    env['DATABASE_URL'] = 'postgresql+asyncpg://application:private-app-canary@127.0.0.1:1/elettra'
    if dsn is not None: env['SUPERVISION_MAINTENANCE_DATABASE_URL'] = dsn
    if config is not None: env['ELETTRA_CONFIG_FILE'] = str(config)
    return subprocess.run([sys.executable, '-m', 'scripts.cleanup_supervision', *args], cwd=ROOT,
                          env=env, capture_output=True, text=True, timeout=20)


def test_cli_help_and_safe_default_do_not_need_a_database():
    result = command(['--help'])
    assert result.returncode == 0 and '--apply' in result.stdout and 'preview' in result.stdout
    assert CleanupOptions().apply is False


def test_no_fallback_to_application_or_operator_dsn():
    result = command()
    assert result.returncode == 2 and 'SUPERVISION_MAINTENANCE_DATABASE_URL' in result.stderr
    assert 'private-app-canary' not in result.stdout+result.stderr


def test_policy_configuration_must_be_explicit_before_connecting():
    result = command(dsn='postgresql://unused:unused@127.0.0.1:1/elettra')
    assert result.returncode == 2 and 'ELETTRA_CONFIG_FILE' in result.stderr


@pytest.mark.parametrize('options', [dict(batch_size=0), dict(batch_size=5001), dict(batch_size=True),
                                   dict(max_batches=0), dict(max_batches=101), dict(apply='yes')])
def test_work_and_mode_limits_are_validated(options):
    with pytest.raises(CleanupError): CleanupOptions(**options)


def test_invalid_dsn_does_not_disclose_driver_details():
    result = command(dsn='postgresql://private-login:private-password-canary@[', config=ROOT/'config/elettra-config.image.yaml')
    assert result.returncode == 1
    assert 'private-password-canary' not in result.stdout+result.stderr
    assert 'private-login' not in result.stdout+result.stderr


def test_malformed_config_does_not_log_secret_source_lines(tmp_path):
    config = tmp_path/'malformed.yaml'
    config.write_text('auth:\n  secret_key: [private-config-canary\n')
    result = command(dsn='postgresql://unused:unused@127.0.0.1:1/elettra', config=config)
    assert result.returncode == 1
    assert 'private-config-canary' not in result.stdout+result.stderr


@pytest.mark.parametrize('case', ['missing', 'malformed', 'unsupported', 'array', 'json_array', 'null', 'empty'])
def test_strict_configuration_refuses_fallback_and_redacts_parser_source(tmp_path, caplog, case):
    from app.core.config import load_config_from_file
    path = tmp_path/('config.txt' if case == 'unsupported' else 'config.json' if case == 'json_array' else 'config.yaml')
    if case != 'missing':
        path.write_text('[private-config-canary' if case == 'malformed' else '[]' if case in {'array', 'json_array'}
                        else 'null' if case == 'null' else '' if case == 'empty' else '{}')
    with pytest.raises(ValueError) as failure:
        load_config_from_file(str(path), strict=True)
    assert 'private-config-canary' not in str(failure.value) + caplog.text
