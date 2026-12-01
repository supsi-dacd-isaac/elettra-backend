"""Login API contracts with explicit offline storage/provider seams."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI, HTTPException
import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.core.auth_counter_config import AuthCounterSettings
from app.core.login_protection import LoginProtection
from app.core.turnstile import TurnstileVerificationError
from app.routers import auth
from app.schemas.auth import UserLogin
from test_support.captcha import CAPTCHA_TEST_TOKEN
from test_support.auth_lifecycle import install_auth_fakes


@pytest.fixture
def login_case(monkeypatch):
    events = []
    window = SimpleNamespace(
        count=0, session=object(), record_failure=AsyncMock(return_value=1), clear=AsyncMock(),
    )

    @asynccontextmanager
    async def open_window(*args, **kwargs):
        events.append("open")
        try:
            yield window
        except BaseException:
            events.append("rollback")
            raise
        events.append("commit")

    store = SimpleNamespace(login_failure_window=open_window)
    captcha = SimpleNamespace(verify=AsyncMock(return_value=None))
    settings = AuthCounterSettings()
    protection = LoginProtection(store, settings, captcha)
    authenticate = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(auth, "authenticate_user", authenticate)
    application = FastAPI()
    application.include_router(auth.router, prefix="/auth")
    install_auth_fakes(application)
    limits = SimpleNamespace(enforce=AsyncMock(return_value=None))
    application.dependency_overrides[auth.get_auth_rate_limiter] = lambda: limits
    application.dependency_overrides[auth.get_login_protection] = lambda: protection
    return SimpleNamespace(
        app=application, events=events, window=window, store=store, captcha=captcha,
        settings=settings, protection=protection, authenticate=authenticate, limits=limits,
    )


async def post(case, **fields):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=case.app), base_url="http://test") as client:
        return await client.post("/auth/login", json={"email": " User@Example.COM ", "password": "synthetic-password", **fields})


def test_login_token_is_optional_write_only_and_not_dumped_or_printed():
    assert UserLogin(email="user", password="password").captcha_token is None
    model = UserLogin(email="user", password="password", captcha_token=CAPTCHA_TEST_TOKEN)
    assert model.captcha_token.get_secret_value() == CAPTCHA_TEST_TOKEN
    assert "captcha_token" not in model.model_dump()
    assert CAPTCHA_TEST_TOKEN not in repr(model)
    assert CAPTCHA_TEST_TOKEN not in model.model_dump_json()
    schema = UserLogin.model_json_schema()
    assert "captcha_token" not in schema["required"]
    assert schema["properties"]["captcha_token"]["anyOf"][0]["writeOnly"]


@pytest.mark.asyncio
async def test_clean_login_needs_no_provider_and_commits_before_returning_token(login_case, monkeypatch):
    def token(**kwargs):
        assert login_case.events[-1] == "open"
        return "synthetic-jwt"

    monkeypatch.setattr(auth, "create_access_token", token)
    response = await post(login_case)
    assert response.status_code == 200
    assert response.json() == {"access_token": "synthetic-jwt", "token_type": "bearer"}
    assert login_case.events[-1] == 'commit'
    login_case.captcha.verify.assert_not_awaited()
    login_case.window.clear.assert_awaited_once()
    login_case.window.record_failure.assert_not_awaited()
    assert login_case.authenticate.await_args.args == (" User@Example.COM ", "synthetic-password", login_case.window.session)


@pytest.mark.asyncio
@pytest.mark.parametrize("count,code,required", [(1, "invalid_credentials", False), (3, "captcha_required", True)])
async def test_failed_credentials_commit_before_returning_the_next_attempt_hint(login_case, count, code, required):
    login_case.authenticate.return_value = None
    login_case.window.record_failure.return_value = count
    response = await post(login_case)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {"detail": {
        "code": code, "message": "Incorrect email or password", "captcha_required": required,
    }}
    assert login_case.events == ["open", "commit"]
    login_case.window.clear.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, ""])
async def test_missing_required_challenge_precedes_all_credential_work(login_case, token):
    login_case.window.count = 3
    response = await post(login_case, captcha_token=token)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "captcha_required"
    assert response.json()["detail"]["captcha_required"] is True
    assert login_case.events == ["open", "rollback"]
    login_case.authenticate.assert_not_awaited()
    login_case.captcha.verify.assert_not_awaited()
    login_case.window.record_failure.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 3])
async def test_submitted_token_is_verified_for_login_before_authentication(login_case, count):
    login_case.window.count = count

    async def authenticate(*args):
        login_case.captcha.verify.assert_awaited_once_with(CAPTCHA_TEST_TOKEN, action="login")
        return SimpleNamespace(id=uuid4())

    login_case.authenticate.side_effect = authenticate
    response = await post(login_case, captcha_token=CAPTCHA_TEST_TOKEN)
    assert response.status_code == 200
    login_case.window.clear.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("code,status", [
    ("captcha_invalid", 403), ("captcha_expired_or_duplicate", 403), ("captcha_unavailable", 503),
])
async def test_provider_errors_preserve_failures_and_never_check_passwords(login_case, code, status):
    login_case.window.count = 3
    login_case.captcha.verify.side_effect = TurnstileVerificationError(code)
    response = await post(login_case, captcha_token=CAPTCHA_TEST_TOKEN)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert response.json()["detail"]["captcha_required"] is True
    assert CAPTCHA_TEST_TOKEN not in response.text
    assert login_case.events == ["open", "rollback"]
    login_case.authenticate.assert_not_awaited()
    login_case.window.record_failure.assert_not_awaited()
    login_case.window.clear.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [123, {}, []])
async def test_wrong_token_types_are_rejected_before_limits_or_storage(login_case, token):
    response = await post(login_case, captcha_token=token)
    assert response.status_code == 422
    assert login_case.events == []
    login_case.limits.enforce.assert_not_awaited()


@pytest.mark.asyncio
async def test_request_quota_runs_before_the_login_guard(login_case):
    login_case.limits.enforce.side_effect = HTTPException(429, "Too many requests", headers={"Retry-After": "17"})
    response = await post(login_case, captcha_token=CAPTCHA_TEST_TOKEN)
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "17"
    assert login_case.events == []
    login_case.captcha.verify.assert_not_awaited()
    login_case.authenticate.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["open", "record", "clear", "commit", "credentials"])
async def test_storage_errors_at_every_phase_fail_closed_without_driver_details(login_case, phase, monkeypatch):
    error = OperationalError("query", {}, Exception("private-driver-details"))
    mint = AsyncMock()
    monkeypatch.setattr(auth, "create_access_token", mint)
    if phase in {"open", "commit"}:
        @asynccontextmanager
        async def window(*args, **kwargs):
            if phase == "open":
                raise error
            yield login_case.window
            raise error
        login_case.store.login_failure_window = window
    elif phase == "record":
        login_case.authenticate.return_value = None
        login_case.window.record_failure.side_effect = error
    elif phase == "clear":
        login_case.window.clear.side_effect = error
    else:
        login_case.authenticate.side_effect = error
    response = await post(login_case)
    assert response.status_code == 503
    assert "private-driver-details" not in response.text
    if phase == 'commit':
        mint.assert_called_once()
    else:
        mint.assert_not_called()


@pytest.mark.asyncio
async def test_credential_lookup_timeout_does_not_issue_a_token(login_case):
    cancelled = asyncio.Event()

    async def stalled(*args):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    login_case.settings.storage_timeout_seconds = 0.02
    login_case.authenticate.side_effect = stalled
    response = await post(login_case)
    assert response.status_code == 503
    assert cancelled.is_set()
    assert login_case.events == ["open", "rollback"]
    login_case.window.clear.assert_not_awaited()
    login_case.window.record_failure.assert_not_awaited()
