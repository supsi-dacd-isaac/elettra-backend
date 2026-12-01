"""Storage-preflight privacy failures do not contact a deployment or mail server."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from app.core.password_recovery_storage import validate_password_recovery_storage


@pytest.mark.asyncio
async def test_recovery_probe_failure_is_actionable_without_echoing_secrets():
    session = SimpleNamespace(execute=AsyncMock(side_effect=OperationalError(
        'private SQL', {'token': 'private-token'}, Exception('private connection DSN'))))
    with pytest.raises(RuntimeError, match='017_password_recovery.sql') as failure:
        await validate_password_recovery_storage(session)
    assert 'private' not in str(failure.value)
    assert session.execute.await_count == 1
