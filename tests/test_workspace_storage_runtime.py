"""Absent-feature compatibility and sanitized workspace storage diagnostics."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from app.core.workspace_storage import validate_workspace_storage, workspace_schema_problems


def test_absent_expansion_is_optional_and_explicit_requirement_fails():
    assert workspace_schema_problems({})==[]
    assert workspace_schema_problems({},enabled=True)==['workspace migration 019 is required when enabled']


@pytest.mark.asyncio
async def test_workspace_catalogue_failure_hides_provider_and_secret_parameters():
    session=SimpleNamespace(execute=AsyncMock(side_effect=OperationalError('private SQL',{'secret':'private-value'},Exception('private-dsn'))))
    with pytest.raises(RuntimeError,match='019_personal_workspaces') as failure:
        await validate_workspace_storage(session)
    assert 'private' not in str(failure.value)


@pytest.mark.asyncio
async def test_unknown_workspace_principal_never_queries_storage():
    session=SimpleNamespace(execute=AsyncMock())
    with pytest.raises(ValueError):await validate_workspace_storage(session,principal='owner')
    session.execute.assert_not_awaited()


def test_migration_is_shipped_in_both_empty_database_artifacts():
    root=Path(__file__).resolve().parents[1]
    migration=(root/'db/migrations/019_personal_workspaces.sql').read_text()
    for name in ['elettra_schema.sql','elettra_schema_init.sql']:
        text=(root/'db'/name).read_text()
        assert migration in text
        assert text.count('-- Incremental schema foundation: 019_personal_workspaces.sql')==1
