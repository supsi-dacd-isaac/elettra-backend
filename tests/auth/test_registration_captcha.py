"""Exercise the real registration route with an offline provider and database.

No application lifespan, deployment services, SQL connection or external HTTP
requests are needed. The same tests also run in the normal prepared API suite.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI
import httpx
import pytest

from app.database import get_async_session
from app.routers import auth, email_verification as api
from app.routers.email_verification import Registration as UserRegister
from app.core.turnstile import TurnstileVerifier
from app.core.turnstile_config import TurnstileSettings
from test_support.captcha import CAPTCHA_TEST_SECRET, CAPTCHA_TEST_TOKEN, offline_turnstile_verifier
from test_support.auth_lifecycle import install_auth_fakes


class FakeRegistrationSession:
    def __init__(self, events):
        self.events = events
        self.users = []
    async def commit(self):
        self.events.append("commit")


@pytest.fixture
def registration(monkeypatch):
    events = []
    database = FakeRegistrationSession(events)
    application = FastAPI()
    application.include_router(api.router, prefix="/auth")
    install_auth_fakes(application)

    async def session():
        yield database

    async def enforce(*args, **kwargs): events.append("limit")
    async def delivery(email): events.append("delivery")
    async def admit(*args, **kwargs): events.append("intent")
    monkeypatch.setattr(api.service, "request_link", admit)
    application.dependency_overrides[api.accepting] = lambda: object()
    application.dependency_overrides[api.limiter] = lambda: SimpleNamespace(enforce=enforce, delivery=delivery)
    application.dependency_overrides[get_async_session] = session
    application.dependency_overrides[auth.get_turnstile_verifier] = offline_turnstile_verifier
    payload = {
        "company_id": str(uuid4()), "full_name": "New user",
        "email": "  New.User@Example.COM ",
        "captcha_token": CAPTCHA_TEST_TOKEN,
    }
    return SimpleNamespace(app=application, events=events, db=database, payload=payload)


async def post(registration, payload=None):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=registration.app), base_url="http://test"
    ) as client:
        return await client.post("/auth/register", json=registration.payload if payload is None else payload)


def provider(registration, payload, *, mode="local", status=200):
    def handler(_request):
        registration.events.append("verify")
        return httpx.Response(status, json=payload)

    settings = TurnstileSettings(
        mode=mode,
        secret_key=CAPTCHA_TEST_SECRET if mode == "local" else "synthetic-live-secret-for-offline-tests-only",
        allowed_hostnames=[] if mode == "local" else ["isaac-elettra.dacd.supsi.ch"],
    )
    registration.app.dependency_overrides[auth.get_turnstile_verifier] = lambda: TurnstileVerifier(
        settings, transport=httpx.MockTransport(handler)
    )


def test_token_is_required_write_only_and_excluded_from_model_dump(registration):
    schema = UserRegister.model_json_schema()
    assert "captcha_token" in schema["required"]
    assert schema["properties"]["captcha_token"]["writeOnly"] is True
    model = UserRegister(**registration.payload)
    assert "captcha_token" not in model.model_dump()
    assert CAPTCHA_TEST_TOKEN not in repr(model)
    assert CAPTCHA_TEST_TOKEN not in model.model_dump_json()


@pytest.mark.asyncio
async def test_success_verifies_before_breach_queries_hashing_and_writes(registration):
    provider(registration, {"success": True, "hostname": "example.com"})
    response = await post(registration)
    assert response.status_code == 202, response.text
    assert registration.events == ["limit", "verify", "delivery", "intent", "commit"]
    assert response.json() == {"status": "accepted"}
    assert not registration.db.users


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, 42, {}])
async def test_wrong_token_types_are_schema_errors_without_side_effects(registration, token):
    response = await post(registration, registration.payload | {"captcha_token": token})
    assert response.status_code == 422
    assert registration.events == []
    assert registration.db.users == []


@pytest.mark.asyncio
async def test_missing_token_is_rejected_even_for_direct_api_clients(registration):
    payload = dict(registration.payload)
    del payload["captcha_token"]
    response = await post(registration, payload)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "email_verification_validation"
    assert registration.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("token,code", [
    ("", "captcha_required"), (" ", "captcha_invalid"),
    ("x" * 2049, "captcha_invalid"), ("not-a-real-token", "captcha_invalid"),
])
async def test_invalid_tokens_have_structured_errors_and_no_writes(registration, token, code):
    response = await post(registration, registration.payload | {"captcha_token": token})
    if not token or len(token) > 2048:
        assert response.status_code == 422
        assert registration.events == []
        return
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == code
    assert registration.events == ["limit"]
    assert registration.db.users == []
    if len(token) > 2048:
        assert token not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("error,status,code", [
    ("invalid-input-response", 403, "captcha_invalid"),
    ("timeout-or-duplicate", 403, "captcha_expired_or_duplicate"),
    ("missing-input-secret", 503, "captcha_unavailable"),
    ("invalid-input-secret", 503, "captcha_unavailable"),
    ("internal-error", 503, "captcha_unavailable"),
])
async def test_provider_rejections_prevent_all_registration_work(registration, error, status, code):
    provider(registration, {"success": False, "error-codes": [error]}, status=400)
    response = await post(registration)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert registration.events == ["limit", "verify"]
    assert registration.db.users == []
    assert CAPTCHA_TEST_TOKEN not in response.text
    assert CAPTCHA_TEST_SECRET not in response.text


@pytest.mark.asyncio
async def test_timeout_is_a_service_error_before_breach_lookup_or_database(registration):
    def handler(request):
        registration.events.append("verify")
        raise httpx.ReadTimeout("private provider details", request=request)

    verifier = TurnstileVerifier(
        TurnstileSettings(mode="local", secret_key=CAPTCHA_TEST_SECRET),
        transport=httpx.MockTransport(handler),
    )
    registration.app.dependency_overrides[auth.get_turnstile_verifier] = lambda: verifier
    response = await post(registration)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "captcha_unavailable"
    assert "private provider details" not in response.text
    assert registration.events == ["limit", "verify"]


@pytest.mark.asyncio
async def test_missing_runtime_configuration_fails_closed_without_network(registration, monkeypatch):
    registration.app.dependency_overrides.pop(auth.get_turnstile_verifier)
    monkeypatch.setattr(auth, "settings", SimpleNamespace(turnstile=None))
    response = await post(registration)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "captcha_unavailable"
    assert registration.events == ["limit"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["staging", "production"])
@pytest.mark.parametrize("hostname,action", [
    ("attacker.example", "register"),
    ("isaac-elettra.dacd.supsi.ch", "login"),
    ("example.com", None),
])
async def test_real_modes_reject_wrong_hostname_action_or_dummy_response(registration, mode, hostname, action):
    provider(registration, {"success": True, "hostname": hostname, "action": action}, mode=mode)
    response = await post(registration, registration.payload | {"captcha_token": "opaque-live-token"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "captcha_invalid"
    assert registration.events == ["limit", "verify"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["staging", "production"])
async def test_real_modes_accept_only_register_action_for_the_allowed_host(registration, mode):
    provider(registration, {
        "success": True, "hostname": "isaac-elettra.dacd.supsi.ch", "action": "register"
    }, mode=mode)
    response = await post(registration, registration.payload | {"captcha_token": "opaque-live-token"})
    assert response.status_code == 202
    assert registration.events[:3] == ["limit", "verify", "delivery"]


@pytest.mark.asyncio
async def test_rate_limit_rejection_runs_before_captcha(registration):
    from fastapi import HTTPException
    limiter = SimpleNamespace(enforce=AsyncMock(side_effect=[
        None, HTTPException(status_code=429, detail="Too many requests", headers={"Retry-After": "60"}),
    ]))
    registration.app.dependency_overrides[api.limiter] = lambda: limiter
    provider(registration, {"success": False, "error-codes": ["invalid-input-response"]})
    first = await post(registration)
    second = await post(registration)
    assert first.status_code == 403
    assert second.status_code == 429
    assert "Retry-After" in second.headers
    assert registration.events == ["verify"]


@pytest.mark.asyncio
async def test_request_never_accepts_a_password_even_after_captcha(registration):
    response = await post(registration, registration.payload | {"password": "MustNotBeAccepted8!"})
    assert response.status_code == 422 and "MustNotBeAccepted8!" not in response.text
    assert registration.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", [{"role": "admin"}, {"password_hash": "caller-controlled"}])
async def test_captcha_does_not_allow_authorization_fields(registration, extra):
    response = await post(registration, registration.payload | extra)
    assert response.status_code == 422
    assert registration.events == []


@pytest.mark.asyncio
async def test_invalid_password_is_rejected_before_contacting_the_provider(registration):
    response = await post(registration, registration.payload | {"password": "weak"})
    assert response.status_code == 422
    assert registration.events == []
