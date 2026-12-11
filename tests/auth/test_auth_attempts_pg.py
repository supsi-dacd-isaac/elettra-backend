"""Real PostgreSQL locking/expiry tests, restricted to a disposable database."""

import asyncio
from pathlib import Path
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlparse

import asyncpg
from fastapi import FastAPI, HTTPException
import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.auth_attempts import AttemptLimit, AuthRequestLimiter, PostgresAuthAttemptStore, validate_auth_attempts_schema
from app.core.auth_counter_config import AuthCounterSettings, RequestLimitPolicy
from app.models import AuthAttemptCounters
from app.core.login_protection import LoginProtection
from test_support.captcha import CAPTCHA_TEST_TOKEN, offline_turnstile_verifier
from test_support.auth_lifecycle import install_auth_fakes


MIGRATION = Path(__file__).resolve().parents[2] / "db/migrations/012_auth_attempt_counters.sql"
HASH_KEY = "dedicated-counter-tests-not-a-runtime-secret"


@pytest_asyncio.fixture
async def sessions():
    url = os.getenv("AUTH_COUNTER_TEST_DATABASE_URL")
    if not url:
        if os.getenv("GITHUB_ACTIONS") == "true":
            pytest.fail("AUTH_COUNTER_TEST_DATABASE_URL is required in CI")
        pytest.skip("Set AUTH_COUNTER_TEST_DATABASE_URL to a disposable local elettra_auth_tests database")
    parsed = urlparse(url)
    if parsed.hostname not in {"127.0.0.1", "localhost"} or parsed.path != "/elettra_auth_tests":
        pytest.fail("Counter SQL tests accept only localhost and database elettra_auth_tests")
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    connection = await asyncpg.connect(dsn)
    try:
        assert await connection.fetchval("SELECT current_database()") == "elettra_auth_tests"
        await connection.execute(MIGRATION.read_text())
        await connection.execute(MIGRATION.read_text())  # Re-applying is safe.
        await connection.execute("TRUNCATE public.auth_attempt_counters")
    finally:
        await connection.close()
    engine = create_async_engine(dsn.replace("postgresql://", "postgresql+asyncpg://", 1), pool_size=5, max_overflow=20)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


def store(sessions):
    return PostgresAuthAttemptStore(sessions, HASH_KEY)


def budget(identity="8.8.8.8", *, maximum=2, window=60, dimension="ip", namespace="login"):
    return AttemptLimit(namespace, dimension, identity, maximum, window)


async def rows(sessions):
    async with sessions() as session:
        return list((await session.scalars(select(AuthAttemptCounters))).all())


def request(address):
    return SimpleNamespace(client=SimpleNamespace(host=address), headers={})


@pytest.mark.asyncio
async def test_migration_model_and_readiness_agree(sessions):
    async with sessions() as session:
        await validate_auth_attempts_schema(session)
        columns = dict((await session.execute(text(
            "SELECT column_name, udt_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='auth_attempt_counters'"
        ))).all())
        assert columns == {"key_hash": "varchar", "events": "_timestamptz", "expires_at": "timestamptz"}
        indexes = set((await session.scalars(text(
            "SELECT indexname FROM pg_indexes WHERE schemaname='public' AND tablename='auth_attempt_counters'"
        ))).all())
        assert {"auth_attempt_counters_pkey", "auth_attempt_counters_expires_at_idx"} <= indexes


@pytest.mark.asyncio
async def test_independent_store_instances_share_the_same_budget(sessions):
    first, second = store(sessions), store(sessions)
    assert await first.consume_limits((budget(),)) == 0
    assert await second.consume_limits((budget(),)) == 0
    assert 1 <= await first.consume_limits((budget(),)) <= 60
    counters = await rows(sessions)
    assert len(counters) == 1
    assert len(counters[0].events) == 2
    assert "8.8.8.8" not in counters[0].key_hash


@pytest.mark.asyncio
async def test_concurrent_requests_cannot_overshoot_a_shared_budget(sessions):
    workers = [store(sessions) for _ in range(4)]
    results = await asyncio.gather(*(
        workers[index % 4].consume_limits((budget(maximum=5),)) for index in range(24)
    ))
    assert results.count(0) == 5
    assert all(result > 0 for result in results if result != 0)
    assert len((await rows(sessions))[0].events) == 5


@pytest.mark.asyncio
async def test_changing_email_cannot_evade_the_ip_budget_or_create_unbounded_rows(sessions):
    limits = AuthRequestLimiter(store(sessions), AuthCounterSettings(login=RequestLimitPolicy(
        ip_limit=2, account_limit=100, pair_limit=100,
    )))
    for index in range(2):
        await limits.enforce("login", request("8.8.8.8"), subject=f"user{index}@example.com")
    for index in range(2, 12):
        with pytest.raises(HTTPException) as exc:
            await limits.enforce("login", request("8.8.8.8"), subject=f"user{index}@example.com")
        assert exc.value.status_code == 429
    assert len(await rows(sessions)) == 5  # IP plus two account/pair combinations.


@pytest.mark.asyncio
async def test_changing_ip_or_email_case_cannot_evade_the_account_budget(sessions):
    limits = AuthRequestLimiter(store(sessions), AuthCounterSettings(login=RequestLimitPolicy(
        ip_limit=100, account_limit=2, pair_limit=100,
    )))
    await limits.enforce("login", request("8.8.8.8"), subject=" User@Example.COM ")
    await limits.enforce("login", request("8.8.4.4"), subject="user@example.com")
    with pytest.raises(HTTPException) as exc:
        await limits.enforce("login", request("1.1.1.1"), subject="USER@example.com")
    assert exc.value.status_code == 429
    assert len(await rows(sessions)) == 6  # Third IP is counted; no third pair.


@pytest.mark.asyncio
async def test_pair_budget_remains_independent_from_other_accounts_or_addresses(sessions):
    limits = AuthRequestLimiter(store(sessions), AuthCounterSettings(login=RequestLimitPolicy(
        ip_limit=100, account_limit=100, pair_limit=1,
    )))
    await limits.enforce("login", request("8.8.8.8"), subject="a@example.com")
    with pytest.raises(HTTPException):
        await limits.enforce("login", request("8.8.8.8"), subject="a@example.com")
    await limits.enforce("login", request("8.8.8.8"), subject="b@example.com")
    await limits.enforce("login", request("8.8.4.4"), subject="a@example.com")


@pytest.mark.asyncio
async def test_multi_dimension_concurrency_locks_consistently(sessions):
    policy = RequestLimitPolicy(ip_limit=100, account_limit=5, pair_limit=100)
    workers = [AuthRequestLimiter(store(sessions), AuthCounterSettings(login=policy)) for _ in range(3)]

    async def attempt(index):
        try:
            await workers[index % 3].enforce("login", request(f"198.51.100.{index + 1}"), subject="shared@example.com")
            return True
        except HTTPException as error:
            assert error.status_code == 429
            return False

    results = await asyncio.gather(*(attempt(index) for index in range(18)))
    assert results.count(True) == 5


@pytest.mark.asyncio
async def test_rejections_do_not_grow_arrays_or_extend_expiry(sessions):
    counters = store(sessions)
    await counters.consume_limits((budget(maximum=1),))
    expires = (await rows(sessions))[0].expires_at
    for _ in range(3):
        assert await counters.consume_limits((budget(maximum=1),)) > 0
    row = (await rows(sessions))[0]
    assert row.expires_at == expires
    assert len(row.events) == 1


@pytest.mark.asyncio
async def test_lowered_limits_wait_for_enough_old_events_to_expire(sessions):
    counters = store(sessions)
    await counters.consume_limits((budget(maximum=3),))
    async with sessions() as session, session.begin():
        await session.execute(text(
            "UPDATE public.auth_attempt_counters SET events=ARRAY[clock_timestamp()-interval '50 seconds', "
            "clock_timestamp()-interval '40 seconds', clock_timestamp()-interval '30 seconds'], "
            "expires_at=clock_timestamp()+interval '30 seconds'"
        ))
    assert 25 <= await counters.consume_limits((budget(maximum=1),)) <= 30


@pytest.mark.asyncio
async def test_timeout_under_lock_contention_rolls_back_and_releases_the_connection(sessions):
    counters = store(sessions)
    await counters.consume_limits((budget(),))
    limiter = AuthRequestLimiter(counters, AuthCounterSettings(storage_timeout_seconds=0.05))
    # Use the same single IP bucket key as enforce(login)'s first dimension.
    async with sessions() as locked, locked.begin():
        await locked.scalar(select(AuthAttemptCounters).with_for_update())
        with pytest.raises(HTTPException) as exc:
            await limiter.enforce("login", request("8.8.8.8"), subject="user@example.com")
        assert exc.value.status_code == 503
    assert len((await rows(sessions))[0].events) == 1
    assert await counters.consume_limits((budget(),)) == 0


@pytest.mark.asyncio
async def test_windows_slide_and_expired_events_are_pruned_without_sleep(sessions):
    counters = store(sessions)
    await counters.consume_limits((budget(),))
    async with sessions() as session, session.begin():
        await session.execute(text(
            "UPDATE public.auth_attempt_counters SET events = ARRAY["
            "clock_timestamp() - interval '61 seconds', clock_timestamp() - interval '30 seconds'], "
            "expires_at=clock_timestamp() + interval '30 seconds'"
        ))
    assert await counters.consume_limits((budget(),)) == 0
    assert 1 <= await counters.consume_limits((budget(),)) <= 30
    assert len((await rows(sessions))[0].events) == 2
    async with sessions() as session, session.begin():
        await session.execute(text(
            "UPDATE public.auth_attempt_counters SET events=ARRAY[clock_timestamp()-interval '61 seconds'], "
            "expires_at=clock_timestamp()-interval '1 second'"
        ))
    assert await counters.consume_limits((budget(),)) == 0
    assert len((await rows(sessions))[0].events) == 1


@pytest.mark.asyncio
async def test_separate_endpoint_namespaces_do_not_consume_each_other(sessions):
    counters = store(sessions)
    assert await counters.consume_limits((budget(maximum=1),)) == 0
    assert await counters.consume_limits((budget(maximum=1, namespace="register"),)) == 0
    assert await counters.consume_limits((budget(maximum=1),)) > 0


@pytest.mark.asyncio
async def test_failure_state_is_normalized_shared_and_clearable_without_resetting_rate_limits(sessions):
    first, second = store(sessions), store(sessions)
    assert await first.count_login_failures("missing@example.com") == 0
    assert await rows(sessions) == []
    await first.consume_limits((budget(maximum=1),))
    assert await first.record_login_failure(" User@Example.COM ") == 1
    assert await second.record_login_failure("user@example.com") == 2
    assert await second.count_login_failures("USER@example.com") == 2
    await first.clear_login_failures("user@example.com")
    assert await second.count_login_failures("user@example.com") == 0
    assert await second.consume_limits((budget(maximum=1),)) > 0


@pytest.mark.asyncio
async def test_concurrent_failure_records_do_not_lose_updates(sessions):
    counters = store(sessions)
    counts = await asyncio.gather(*(counters.record_login_failure("user@example.com") for _ in range(24)))
    assert sorted(counts) == list(range(1, 25))
    assert await store(sessions).count_login_failures("user@example.com") == 24


@pytest.mark.asyncio
async def test_failure_expiry_and_memory_bound_are_enforced(sessions):
    counters = store(sessions)
    await counters.record_login_failure("user@example.com")
    async with sessions() as session, session.begin():
        await session.execute(text(
            "UPDATE public.auth_attempt_counters SET events=ARRAY[clock_timestamp()-interval '601 seconds', "
            "clock_timestamp()-interval '300 seconds']"
        ))
    assert await counters.count_login_failures("user@example.com") == 1
    assert await counters.record_login_failure("user@example.com") == 2
    async with sessions() as session, session.begin():
        await session.execute(text("UPDATE public.auth_attempt_counters SET events=array_fill(clock_timestamp(), ARRAY[1000])"))
    assert await counters.record_login_failure("user@example.com") == 1000
    assert len((await rows(sessions))[0].events) == 1000


@pytest.mark.asyncio
async def test_cleanup_is_bounded_and_skips_locked_rows(sessions):
    counters = store(sessions)
    async with sessions() as session, session.begin():
        for index in range(4):
            await session.execute(text(
                "INSERT INTO public.auth_attempt_counters(key_hash,expires_at) "
                "VALUES (:key, clock_timestamp()-interval '1 second')"
            ), {"key": f"{index:064x}"})
    await counters.cleanup_expired(batch_size=2)
    assert len(await rows(sessions)) == 2
    async with sessions() as locked, locked.begin():
        await locked.scalar(select(AuthAttemptCounters).order_by(AuthAttemptCounters.key_hash).limit(1).with_for_update())
        await counters.cleanup_expired()
        assert len(await rows(sessions)) == 1
    await counters.cleanup_expired()
    assert await rows(sessions) == []


@pytest.mark.asyncio
async def test_missing_migration_fails_startup_and_authentication_closed(sessions):
    async with sessions() as session, session.begin():
        await session.execute(text("DROP TABLE public.auth_attempt_counters"))
    async with sessions() as session:
        with pytest.raises(RuntimeError, match="012_auth_attempt_counters.sql"):
            await validate_auth_attempts_schema(session)
    with pytest.raises(HTTPException) as exc:
        await AuthRequestLimiter(store(sessions), AuthCounterSettings()).enforce("login", request("8.8.8.8"), subject="user")
    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_request_budgets_commit_before_captcha_rejection(sessions):
    from app.database import get_async_session
    from app.routers import auth, email_verification as api
    from test_support.captcha import offline_turnstile_verifier
    application = FastAPI()
    application.include_router(api.router, prefix="/auth")
    install_auth_fakes(application)
    policy = RequestLimitPolicy(window_seconds=3600, ip_limit=2, account_limit=2, pair_limit=2)
    limiter = api.service.VerificationLimiter(store(sessions), policy)
    application.dependency_overrides[api.accepting] = lambda: object()
    application.dependency_overrides[api.limiter] = lambda: limiter
    application.dependency_overrides[auth.get_turnstile_verifier] = offline_turnstile_verifier

    async def unused_session():
        yield object()  # Any registration query would fail this test.

    application.dependency_overrides[get_async_session] = unused_session
    payload = {"company_id": "11111111-1111-4111-8111-111111111111", "full_name": "Test user",
               "email": "test@example.com", "captcha_token": "rejected-token"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://test") as client:
        assert (await client.post("/auth/register", json=payload)).status_code == 403
        assert (await client.post("/auth/register", json=payload)).status_code == 403
        assert (await client.post("/auth/register", json=payload)).status_code == 429
    assert [len(row.events) for row in await rows(sessions)] == [2, 2, 2]


@pytest.mark.asyncio
async def test_login_uses_shared_limits_before_checking_credentials(sessions, monkeypatch):
    from app.routers import auth
    application = FastAPI()
    application.include_router(auth.router, prefix="/auth")
    install_auth_fakes(application)
    policy = RequestLimitPolicy(ip_limit=2, account_limit=2, pair_limit=2)
    limiter = AuthRequestLimiter(store(sessions), AuthCounterSettings(login=policy))
    application.dependency_overrides[auth.get_auth_rate_limiter] = lambda: limiter
    application.dependency_overrides[auth.get_login_protection] = lambda: LoginProtection(
        store(sessions), AuthCounterSettings(), offline_turnstile_verifier(),
    )
    authenticate = AsyncMock(return_value=None)
    monkeypatch.setattr(auth, "authenticate_user", authenticate)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://test") as client:
        payload = {"email": "test@example.com", "password": "invalid"}
        assert (await client.post("/auth/login", json=payload)).status_code == 401
        assert (await client.post("/auth/login", json=payload)).status_code == 401
        assert (await client.post("/auth/login", json=payload)).status_code == 429
    assert authenticate.await_count == 2
    assert await store(sessions).count_login_failures("test@example.com") == 2


@pytest.fixture
def protected_login(sessions, monkeypatch):
    """The actual route/guard/store with only credentials and provider offline."""
    from app.routers import auth

    application = FastAPI()
    application.include_router(auth.router, prefix="/auth")
    install_auth_fakes(application)
    policy = RequestLimitPolicy(ip_limit=100, account_limit=100, pair_limit=100)
    settings = AuthCounterSettings(login=policy)
    verifier = offline_turnstile_verifier()
    verify = AsyncMock(wraps=verifier.verify)
    captcha = SimpleNamespace(verify=verify)
    authenticate = AsyncMock(return_value=None)
    monkeypatch.setattr(auth, "authenticate_user", authenticate)
    # A new guard/store per request models separate workers, not shared memory.
    application.dependency_overrides[auth.get_login_protection] = lambda: LoginProtection(
        store(sessions), settings, captcha,
    )
    application.dependency_overrides[auth.get_auth_rate_limiter] = lambda: AuthRequestLimiter(store(sessions), settings)
    return SimpleNamespace(
        app=application, settings=settings, verify=verify, authenticate=authenticate,
        sessions=sessions, store=store(sessions),
    )


async def login_request(context, *, email="test@example.com", token=None, address="8.8.8.8", password="invalid"):
    transport = httpx.ASGITransport(app=context.app, client=(address, 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        payload = {"email": email, "password": password}
        if token is not None:
            payload["captcha_token"] = token
        return await client.post("/auth/login", json=payload)


@pytest.mark.asyncio
async def test_third_failure_requires_next_captcha_and_verified_success_resets_only_failures(protected_login):
    import jwt
    from uuid import uuid4
    from app.routers import auth

    context = protected_login
    for index in range(3):
        response = await login_request(context)
        assert response.status_code == 401
        assert response.json()["detail"]["captcha_required"] is (index == 2)
    assert await context.store.count_login_failures("test@example.com") == 3
    assert (await login_request(context)).status_code == 403
    user_id = uuid4()
    context.authenticate.return_value = SimpleNamespace(id=user_id)
    assert (await login_request(context, password="correct")).status_code == 403
    assert context.authenticate.await_count == 3  # Even a correct password cannot bypass CAPTCHA.
    response = await login_request(context, token=CAPTCHA_TEST_TOKEN, password="correct")
    assert response.status_code == 200
    claims = jwt.decode(response.json()["access_token"], auth.settings.secret_key, algorithms=[auth.settings.algorithm])
    assert claims["sub"] == str(user_id)
    assert await context.store.count_login_failures("test@example.com") == 0
    # Request quotas survive successful CAPTCHA/login and failure-state cleanup.
    assert sorted(len(row.events) for row in await rows(context.sessions)) == [6, 6, 6]
    assert (await login_request(context, password="correct")).status_code == 200
    context.verify.assert_awaited_once_with(CAPTCHA_TEST_TOKEN, action="login")


@pytest.mark.asyncio
async def test_valid_captcha_with_bad_password_preserves_gate_and_invalid_captcha_does_not_reset_it(protected_login):
    context = protected_login
    for _ in range(3):
        await login_request(context)
    rejected = await login_request(context, token="rejected-token")
    assert rejected.status_code == 403
    assert rejected.json()["detail"]["code"] == "captcha_invalid"
    assert await context.store.count_login_failures("test@example.com") == 3
    assert context.authenticate.await_count == 3
    response = await login_request(context, token=CAPTCHA_TEST_TOKEN)
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "captcha_required"
    assert await context.store.count_login_failures("test@example.com") == 4
    assert (await login_request(context)).status_code == 403
    assert context.authenticate.await_count == 4


@pytest.mark.asyncio
async def test_failure_gate_follows_normalized_email_across_ips_and_unknown_accounts(protected_login):
    context = protected_login
    for index, email in enumerate([" Test@Example.COM ", "test@example.com", "TEST@EXAMPLE.COM"]):
        assert (await login_request(context, email=email, address=f"198.51.100.{index + 1}")).status_code == 401
    assert (await login_request(context, address="1.1.1.1")).status_code == 403
    assert await context.store.count_login_failures("test@example.com") == 3
    assert (await login_request(context, email="different@example.com")).status_code == 401
    assert await context.store.count_login_failures("different@example.com") == 1
    context.verify.assert_not_awaited()


@pytest.mark.asyncio
async def test_expired_failure_window_allows_login_without_captcha(protected_login):
    from uuid import uuid4
    context = protected_login
    for _ in range(3):
        await login_request(context)
    key = context.store._key("login_failures", "account", "test@example.com", 600)
    async with context.sessions() as session, session.begin():
        await session.execute(text(
            "UPDATE public.auth_attempt_counters SET events=array_fill(clock_timestamp()-interval '601 seconds', ARRAY[3]), "
            "expires_at=clock_timestamp()-interval '1 second' WHERE key_hash=:key"
        ), {"key": key})
    context.authenticate.return_value = SimpleNamespace(id=uuid4())
    assert (await login_request(context)).status_code == 200
    context.verify.assert_not_awaited()
    assert await context.store.count_login_failures("test@example.com") == 0


@pytest.mark.asyncio
async def test_parallel_password_attempts_cannot_bypass_the_three_failure_gate(protected_login):
    context = protected_login

    async def incorrect(*args):
        await asyncio.sleep(0)  # Yield while the DB lock is held to force contention.
        return None

    context.authenticate.side_effect = incorrect
    responses = await asyncio.gather(*(login_request(context) for _ in range(18)))
    assert [response.status_code for response in responses].count(401) == 3
    assert [response.status_code for response in responses].count(403) == 15
    assert context.authenticate.await_count == 3
    assert await context.store.count_login_failures("test@example.com") == 3
    context.verify.assert_not_awaited()


@pytest.mark.asyncio
async def test_locked_failure_row_times_out_closed_and_recovers_after_release(protected_login):
    from uuid import uuid4
    context = protected_login
    await context.store.record_login_failure("test@example.com")
    context.settings.storage_timeout_seconds = 0.05
    key = context.store._key("login_failures", "account", "test@example.com", 600)
    async with context.sessions() as session, session.begin():
        await session.scalar(select(AuthAttemptCounters).where(AuthAttemptCounters.key_hash == key).with_for_update())
        assert (await login_request(context)).status_code == 503
        context.authenticate.assert_not_awaited()
    assert await context.store.count_login_failures("test@example.com") == 1
    context.settings.storage_timeout_seconds = 5
    context.authenticate.return_value = SimpleNamespace(id=uuid4())
    assert (await login_request(context)).status_code == 200


@pytest.mark.asyncio
async def test_cancelling_password_lookup_rolls_back_and_releases_failure_lock(protected_login):
    from uuid import uuid4
    context = protected_login
    await context.store.record_login_failure("test@example.com")
    started = asyncio.Event()

    async def stalled(*args):
        started.set()
        await asyncio.Event().wait()

    context.authenticate.side_effect = stalled
    task = asyncio.create_task(login_request(context))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await context.store.count_login_failures("test@example.com") == 1
    context.authenticate.side_effect = None
    context.authenticate.return_value = SimpleNamespace(id=uuid4())
    assert (await login_request(context)).status_code == 200


@pytest.mark.asyncio
async def test_actual_login_dependencies_password_hash_query_and_jwt_on_disposable_database(sessions, monkeypatch):
    """Exercise the unmocked credential path and all real dependency factories."""
    from uuid import uuid4
    import jwt
    from app.models import Base, GtfsAgencies, Users
    from app.routers import auth

    # Only these two real model tables are needed by credential authentication.
    # `sessions` has already verified the disposable loopback DB target.
    tables = [GtfsAgencies.__table__, Users.__table__]
    async with sessions() as session, session.begin():
        connection = await session.connection()
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        agency_id, user_id = uuid4(), uuid4()
        session.add(GtfsAgencies(
            id=agency_id, gtfs_agency_id="captcha-test", agency_name="Test agency",
            agency_url="https://example.com", agency_timezone="Europe/Zurich",
        ))
        await session.flush()
        session.add(Users(
            id=user_id, company_id=agency_id, email="real@example.com", full_name="Test user",
            role="analyst", password_hash=auth.get_password_hash("Synthetic!Passw0rdXy"),
        ))
    try:
        monkeypatch.setattr(auth, "AsyncSessionLocal", sessions)
        monkeypatch.setattr(auth, "settings", auth.settings.model_copy(update={"auth_counters": AuthCounterSettings()}))
        application = FastAPI()
        application.include_router(auth.router, prefix="/auth")
        install_auth_fakes(application)
        application.dependency_overrides[auth.get_turnstile_verifier] = offline_turnstile_verifier
        context = SimpleNamespace(app=application)
        for index in range(3):
            response = await login_request(context, email=" REAL@EXAMPLE.COM ")
            assert response.status_code == 401
            assert response.json()["detail"]["captcha_required"] is (index == 2)
        assert (await login_request(context, email="real@example.com", password="Synthetic!Passw0rdXy")).status_code == 403
        response = await login_request(context, email="REAL@example.com", password="Synthetic!Passw0rdXy", token=CAPTCHA_TEST_TOKEN)
        assert response.status_code == 200
        claims = jwt.decode(response.json()["access_token"], auth.settings.secret_key, algorithms=[auth.settings.algorithm])
        assert claims["sub"] == str(user_id)
        assert (await login_request(context, email="real@example.com", password="Synthetic!Passw0rdXy")).status_code == 200
        assert await auth.get_auth_attempt_store().count_login_failures("real@example.com") == 0
        # The unknown-email response has the same public contract as bad credentials.
        missing = await login_request(context, email="missing@example.com")
        assert missing.status_code == 401
        assert missing.json()["detail"] == {
            "code": "invalid_credentials", "message": "Incorrect email or password", "captcha_required": False,
        }
    finally:
        async with sessions() as session, session.begin():
            connection = await session.connection()
            await connection.run_sync(lambda sync: Base.metadata.drop_all(sync, tables=tables))
