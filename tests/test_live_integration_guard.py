"""The test-only ASGI fixture must reject real deployments before app imports."""
from pathlib import Path
import pytest
from test_support.integration_guard import validate_context

RUN_ID = 'a' * 32
DSN = 'postgresql+asyncpg://admin:admin@127.0.0.1:5432/elettra_live_tests'


def test_accepts_only_matching_disposable_marker_and_known_synthetic_role(tmp_path):
    marker = tmp_path / 'marker'
    marker.write_text(RUN_ID + '\n')
    assert validate_context({'ELETTRA_INTEGRATION_RUN_ID': RUN_ID, 'DATABASE_URL': DSN}, marker) == RUN_ID


@pytest.mark.parametrize('value', ['', 'x' * 32, 'A' * 32, 'a' * 31])
def test_rejects_missing_or_invalid_run_id_before_loading_application(tmp_path, value):
    marker = tmp_path / 'marker'
    marker.write_text(RUN_ID)
    with pytest.raises(RuntimeError, match='marker'):
        validate_context({'ELETTRA_INTEGRATION_RUN_ID': value, 'DATABASE_URL': DSN}, marker)


@pytest.mark.parametrize('dsn', [
    DSN.replace('/elettra_live_tests', '/elettra'), DSN.replace('127.0.0.1', 'db'),
    DSN.replace(':5432/', ':9004/'), DSN.replace('admin:admin', 'real:private'),
    DSN + '?sslmode=disable', DSN + '#real', DSN.replace('postgresql+asyncpg:', 'sqlite:'),
])
def test_rejects_deployment_database_even_with_test_run_id(tmp_path, dsn):
    marker = tmp_path / 'marker'
    marker.write_text(RUN_ID)
    with pytest.raises(RuntimeError, match='isolated loopback'):
        validate_context({'ELETTRA_INTEGRATION_RUN_ID': RUN_ID, 'DATABASE_URL': dsn}, marker)


def test_a_run_id_alone_cannot_enable_the_fixture(tmp_path):
    with pytest.raises(RuntimeError, match='marker'):
        validate_context({'ELETTRA_INTEGRATION_RUN_ID': RUN_ID, 'DATABASE_URL': DSN}, tmp_path / 'absent')
    marker = tmp_path / 'marker'
    marker.write_text('b' * 32)
    with pytest.raises(RuntimeError, match='marker'):
        validate_context({'ELETTRA_INTEGRATION_RUN_ID': RUN_ID, 'DATABASE_URL': DSN}, marker)
