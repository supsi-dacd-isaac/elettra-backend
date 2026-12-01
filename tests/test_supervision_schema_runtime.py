"""Offline checks of migration-013 failure behavior, without deployment access."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import Response
import pytest
from sqlalchemy.exc import OperationalError

from app.core.supervision_schema import validate_supervision_schema


@pytest.mark.asyncio
async def test_catalogue_failure_is_actionable_and_does_not_expose_driver_details():
    session = SimpleNamespace(execute=AsyncMock(side_effect=OperationalError('secret SQL', {}, Exception('private DSN'))))
    with pytest.raises(RuntimeError, match='013_supervision_schema.sql') as failure:
        await validate_supervision_schema(session)
    assert 'secret SQL' not in str(failure.value)
    assert 'private DSN' not in str(failure.value)


@pytest.mark.asyncio
@pytest.mark.parametrize('phase', ['startup', 'readiness'])
async def test_missing_supervision_storage_prevents_startup_and_healthy_readiness(monkeypatch, phase):
    import main

    class MissingSession:
        async def execute(self, statement, parameters=None):
            if 'supervision_schema_probe' in str(statement):
                raise OperationalError('probe', {}, Exception('missing migration 013'))
            assert str(statement) == 'SELECT 1'
            return SimpleNamespace(fetchone=lambda: (1,))

    class SessionContext:
        async def __aenter__(self):
            return MissingSession()

        async def __aexit__(self, *_args):
            pass

    async def sessions():
        yield MissingSession()

    monkeypatch.setattr(main, 'validate_runtime_secrets', lambda settings: None)
    monkeypatch.setattr(main, 'runtime_release_configuration', lambda: {})
    monkeypatch.setattr(main, 'AsyncSessionLocal', SessionContext)
    monkeypatch.setattr(main, 'get_async_session', sessions)
    monkeypatch.setattr(main, 'validate_elevation_jobs_schema', AsyncMock(return_value=None))
    monkeypatch.setattr(main, 'validate_auth_attempts_schema', AsyncMock(return_value=None))
    monkeypatch.setattr(main, 'validate_supervision_schema', validate_supervision_schema)
    monkeypatch.setattr(main, 'probe_elevation_profiles_store', AsyncMock(return_value='Test profile store'))
    monkeypatch.setattr(main, 'configured_release', lambda: None)
    monkeypatch.setattr(main, 'probe_configured_model_immutable', lambda: None)
    if phase == 'startup':
        with pytest.raises(RuntimeError, match='013_supervision_schema.sql'):
            async with main.lifespan(main.app):
                pytest.fail('Startup yielded without supervision storage')
    else:
        response = Response()
        payload = await main.readiness_check(response)
        assert response.status_code == 503
        assert payload.services['database'].status == 'unhealthy'
        assert '013_supervision_schema.sql' in payload.services['database'].message


@pytest.mark.asyncio
async def test_liveness_does_not_depend_on_supervision_storage(monkeypatch):
    import main

    probe = AsyncMock(side_effect=AssertionError('Liveness must not probe audit storage'))
    monkeypatch.setattr(main, 'validate_supervision_schema', probe)
    response = Response()
    assert (await main.health_check(response))['status'] == 'healthy'
    probe.assert_not_awaited()
