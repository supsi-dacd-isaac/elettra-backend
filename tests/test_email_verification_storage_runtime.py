"""Catalogue failures and absent-feature compatibility require no database."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from app.core.email_verification_storage import (
    validate_email_verification_storage, verification_schema_problems,
)


@pytest.mark.asyncio
async def test_verification_probe_redacts_database_and_token_diagnostics():
    session = SimpleNamespace(execute=AsyncMock(side_effect=OperationalError(
        'private SQL', {'token': 'private proof'}, Exception('private DSN/password'))))
    with pytest.raises(RuntimeError, match='018_email_verification.sql') as failure:
        await validate_email_verification_storage(session)
    assert 'private' not in str(failure.value)
    assert session.execute.await_count == 1


@pytest.mark.asyncio
async def test_unknown_service_principal_is_rejected_before_database_io():
    session = SimpleNamespace(execute=AsyncMock())
    with pytest.raises(ValueError, match='principal'):
        await validate_email_verification_storage(session, principal='owner')
    session.execute.assert_not_awaited()


def test_absent_storage_is_optional_until_enabled():
    assert verification_schema_problems({}) == []
    assert verification_schema_problems({}, enabled=True) == ['email verification migration 018 is required when enabled']


def test_incremental_migration_is_in_both_empty_database_artifacts():
    root = Path(__file__).resolve().parents[1]
    migration = (root/'db/migrations/018_email_verification.sql').read_text()
    for name in ['elettra_schema.sql', 'elettra_schema_init.sql']:
        source = (root/'db'/name).read_text()
        assert source.count('-- Incremental schema foundation: 018_email_verification.sql') == 1
        assert migration in source
