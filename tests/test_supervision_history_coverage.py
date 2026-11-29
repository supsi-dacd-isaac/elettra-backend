"""Coverage must not invent observations removed by pruning or lost on restore."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.core.supervision_config import SupervisionSettings
from app.services.supervision import SupervisionReader


@pytest.mark.asyncio
async def test_longer_policy_does_not_expand_guaranteed_history_past_persisted_floors():
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    state = SimpleNamespace(activated_at=now-timedelta(days=500), activity_history_from=now-timedelta(days=180),
                            security_history_from=now-timedelta(days=30), sessions_history_from=now-timedelta(days=60))
    db = SimpleNamespace(scalar=AsyncMock(return_value=now), get=AsyncMock(return_value=state))
    policy = SupervisionSettings(activity_retention_days=365, security_retention_days=365, ended_session_retention_days=365)
    reader = SupervisionReader(db, None, None, None, policy)
    await reader.initialize()
    # Remaining partial historical rows can still be selected; only the claim
    # of completeness is constrained by the durable deletion boundaries.
    assert reader.activity_cutoff == now-timedelta(days=365)
    meta = reader.meta(['logins', 'submissions', 'security_rejections', 'sessions'], (now-timedelta(days=100), now))
    assert meta.activity_retained_from == state.activity_history_from
    assert meta.security_retained_from == state.security_history_from
    assert meta.sessions_retained_from == state.sessions_history_from
    assert meta.coverage['logins'].complete and not meta.coverage['security_rejections'].complete
    assert not meta.coverage_complete_for_requested_window
    assert reader.meta(['logins', 'sessions', 'security_rejections'], (now-timedelta(days=20), now)).coverage_complete_for_requested_window


@pytest.mark.asyncio
async def test_restore_floor_marks_older_observations_partial_without_changing_saved_work():
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    floor = now-timedelta(hours=1)
    state = SimpleNamespace(activated_at=now-timedelta(days=500), activity_history_from=floor,
                            security_history_from=floor, sessions_history_from=floor)
    db = SimpleNamespace(scalar=AsyncMock(return_value=now), get=AsyncMock(return_value=state))
    reader = SupervisionReader(db, None, None, None, SupervisionSettings())
    await reader.initialize()
    assert not reader.meta(['logins'], (now-timedelta(days=1), now)).coverage_complete_for_requested_window
    assert reader.meta(['logins'], (now-timedelta(minutes=30), now)).coverage_complete_for_requested_window
    assert reader.meta(['saved_work']).coverage['saved_work'].current_records_only
    assert reader.meta(['saved_work']).coverage_complete_for_requested_window
