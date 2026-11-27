"""Authentication budget contracts without a database or external services."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import HTTPException
from pydantic import ValidationError
import pytest
from sqlalchemy.exc import OperationalError

from app.core.auth_attempts import (
    AttemptLimit, AuthRequestLimiter, PostgresAuthAttemptStore, validate_auth_attempts_schema,
)
from app.core.auth_counter_config import AuthCounterSettings, RequestLimitPolicy
from app.core.config import get_settings


def request(peer="203.0.113.10", forwarded=""):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers={"x-real-ip": forwarded})


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,window,ip,account,pair", [
    ("login", 60, 60, 20, 10), ("register", 3600, 30, 5, 5), ("email_check", 60, 60, 20, 20),
])
async def test_each_endpoint_has_distinct_ip_account_and_pair_budgets(kind, window, ip, account, pair, monkeypatch):
    monkeypatch.setenv("ELETTRA_TESTING", "1")
    store = SimpleNamespace(consume_limits=AsyncMock(return_value=0))
    await AuthRequestLimiter(store, AuthCounterSettings()).enforce(kind, request(), subject=" User@Example.COM ")
    limits = store.consume_limits.await_args.args[0]
    assert [(item.namespace, item.dimension, item.maximum, item.window_seconds) for item in limits] == [
        (kind, "ip", ip, window), (kind, "account", account, window), (kind, "pair", pair, window),
    ]
    assert limits[0].identity == "203.0.113.10"
    assert limits[1].identity == "user@example.com"
    assert "user@example.com" in limits[2].identity
    assert store.consume_limits.await_count == 1  # No ELETTRA_TESTING bypass.


@pytest.mark.asyncio
@pytest.mark.parametrize("peer,forwarded,expected", [
    ("10.0.0.2", "198.51.100.5", "198.51.100.5"),
    ("8.8.8.8", "198.51.100.5", "8.8.8.8"),
])
async def test_counter_identity_preserves_the_existing_proxy_boundary(peer, forwarded, expected):
    store = SimpleNamespace(consume_limits=AsyncMock(return_value=0))
    await AuthRequestLimiter(store, AuthCounterSettings()).enforce("login", request(peer, forwarded), subject="user")
    assert store.consume_limits.await_args.args[0][0].identity == expected


@pytest.mark.asyncio
async def test_retry_after_is_returned_without_extending_the_window():
    store = SimpleNamespace(consume_limits=AsyncMock(return_value=17))
    with pytest.raises(HTTPException) as exc:
        await AuthRequestLimiter(store, AuthCounterSettings()).enforce("login", request(), subject="user")
    assert exc.value.status_code == 429
    assert exc.value.headers == {"Retry-After": "17"}


@pytest.mark.asyncio
async def test_storage_failure_is_closed_and_does_not_expose_the_driver_error():
    store = SimpleNamespace(consume_limits=AsyncMock(side_effect=OperationalError(
        "query", {}, Exception("private-db-details"),
    )))
    with pytest.raises(HTTPException) as exc:
        await AuthRequestLimiter(store, AuthCounterSettings()).enforce("login", request(), subject="user")
    assert exc.value.status_code == 503
    assert "private-db-details" not in str(exc.value)


@pytest.mark.asyncio
async def test_store_timeout_is_bounded_and_cancels_the_operation():
    cancelled = asyncio.Event()

    async def consume(*_args, **_kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    store = SimpleNamespace(consume_limits=consume)
    with pytest.raises(HTTPException) as exc:
        await AuthRequestLimiter(store, AuthCounterSettings(storage_timeout_seconds=0.02)).enforce(
            "login", request(), subject="user",
        )
    assert exc.value.status_code == 503
    assert cancelled.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [None, False, "17", -1])
async def test_invalid_storage_results_cannot_allow_authentication(outcome):
    store = SimpleNamespace(consume_limits=AsyncMock(return_value=outcome))
    with pytest.raises(HTTPException) as exc:
        await AuthRequestLimiter(store, AuthCounterSettings()).enforce("login", request(), subject="user")
    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_request_cancellation_propagates():
    store = SimpleNamespace(consume_limits=AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await AuthRequestLimiter(store, AuthCounterSettings()).enforce("login", request(), subject="user")


def test_hash_keys_hide_identity_and_separate_purposes_windows_and_secrets():
    store = PostgresAuthAttemptStore(None, "test-counter-secret")
    key = store._key("login", "account", "private@example.com", 60)
    assert len(key) == 64
    assert "private" not in key
    assert key == store._key("login", "account", "private@example.com", 60)
    assert key != store._key("register", "account", "private@example.com", 60)
    assert key != store._key("login", "account", "private@example.com", 600)
    assert key != PostgresAuthAttemptStore(None, "another-secret")._key("login", "account", "private@example.com", 60)


@pytest.mark.parametrize("field", ["window_seconds", "ip_limit", "account_limit", "pair_limit"])
@pytest.mark.parametrize("value", [0, -1])
def test_configuration_cannot_disable_a_budget(field, value):
    with pytest.raises(ValidationError):
        RequestLimitPolicy(**{field: value})


@pytest.mark.parametrize("values", [
    {"window_seconds": 86401}, {"ip_limit": 1001}, {"account_limit": 1001},
    {"pair_limit": 1001}, {"ip_limt": 10},
])
def test_out_of_bounds_or_misspelled_policies_are_rejected(values):
    with pytest.raises(ValidationError):
        RequestLimitPolicy(**values)


@pytest.mark.parametrize("values", [
    {"failure_window_seconds": 0}, {"cleanup_batch_size": 0}, {"cleanup_batch_size": 1001},
    {"storage_timeout_seconds": 0}, {"storage_timeout_seconds": "nan"},
    {"login_failure_threshold": 0}, {"login_failure_threshold": 1001},
])
def test_counter_settings_validate_retention_cleanup_and_deadlines(values):
    with pytest.raises(ValidationError):
        AuthCounterSettings(**values)


def test_environment_overrides_reach_each_counter_policy(monkeypatch, tmp_path):
    config = Path(__file__).resolve().parents[2] / "config/elettra-config.image.yaml"
    monkeypatch.chdir(tmp_path)  # Do not load a developer's ignored .env.
    monkeypatch.setenv("ELETTRA_CONFIG_FILE", str(config))
    for name, value in {
        "AUTH_LOGIN_WINDOW_SECONDS": "90", "AUTH_LOGIN_PAIR_LIMIT": "7",
        "AUTH_REGISTER_IP_LIMIT": "12", "AUTH_REGISTER_ACCOUNT_LIMIT": "3",
        "AUTH_EMAIL_CHECK_PAIR_LIMIT": "9", "AUTH_COUNTER_FAILURE_WINDOW_SECONDS": "300",
        "AUTH_COUNTER_CLEANUP_BATCH_SIZE": "32", "AUTH_COUNTER_STORAGE_TIMEOUT_SECONDS": "2.5",
        "AUTH_COUNTER_LOGIN_FAILURE_THRESHOLD": "4",
    }.items():
        monkeypatch.setenv(name, value)
    settings = get_settings().auth_counters
    assert settings.login.window_seconds == 90
    assert settings.login.pair_limit == 7
    assert settings.registration.ip_limit == 12
    assert settings.registration.account_limit == 3
    assert settings.email_check.pair_limit == 9
    assert settings.failure_window_seconds == 300
    assert settings.cleanup_batch_size == 32
    assert settings.storage_timeout_seconds == 2.5
    assert settings.login_failure_threshold == 4


@pytest.mark.parametrize("value", ["", "0", "not-a-number"])
def test_invalid_environment_budget_does_not_fall_back_to_defaults(monkeypatch, tmp_path, value):
    config = Path(__file__).resolve().parents[2] / "config/elettra-config.image.yaml"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ELETTRA_CONFIG_FILE", str(config))
    monkeypatch.setenv("AUTH_REGISTER_IP_LIMIT", value)
    with pytest.raises(ValidationError):
        get_settings()


@pytest.mark.asyncio
async def test_missing_schema_reports_the_required_migration():
    session = SimpleNamespace(execute=AsyncMock(side_effect=OperationalError("query", {}, Exception("private"))))
    with pytest.raises(RuntimeError, match="012_auth_attempt_counters.sql") as exc:
        await validate_auth_attempts_schema(session)
    assert "private" not in str(exc.value)


@pytest.mark.asyncio
async def test_schema_probe_is_read_only():
    session = SimpleNamespace(execute=AsyncMock())
    await validate_auth_attempts_schema(session)
    sql = str(session.execute.await_args.args[0])
    assert "LIMIT 0" in sql
    assert "CREATE" not in sql
