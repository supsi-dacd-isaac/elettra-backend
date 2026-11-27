"""Isolated regressions for Turnstile configuration and server verification.

These tests do not import main or access a database. All HTTP is simulated.
"""

import asyncio
from pathlib import Path
from urllib.parse import parse_qs

import httpx
from pydantic import ValidationError
import pytest
import yaml

from app.core.config import Settings, get_settings
from app.core.turnstile import SITEVERIFY_URL, TurnstileVerifier, TurnstileVerificationError
from app.core.turnstile_config import TurnstileSettings, TURNSTILE_TEST_SECRET_KEYS


TEST_SECRET = "1x0000000000000000000000000000000AA"
LIVE_SECRET = "synthetic-live-secret-for-offline-tests-only"
DUMMY_TOKEN = "XXXX.DUMMY.TOKEN.XXXX"
HOSTNAME = "isaac-elettra.dacd.supsi.ch"
BASELINE_CONFIG = Path(__file__).resolve().parents[2] / "config/elettra-config.image.yaml"


@pytest.fixture(autouse=True)
def isolate_turnstile_environment(monkeypatch):
    for key in (
        "TURNSTILE", "TURNSTILE_MODE", "TURNSTILE_SECRET_KEY",
        "TURNSTILE_ALLOWED_HOSTNAMES", "TURNSTILE_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(key, raising=False)


def configuration(mode="production", **overrides):
    values = {
        "mode": mode,
        "secret_key": TEST_SECRET if mode == "local" else LIVE_SECRET,
        "allowed_hostnames": [] if mode == "local" else [HOSTNAME],
    }
    return TurnstileSettings(**(values | overrides))


def app_settings(**overrides):
    values = yaml.safe_load(BASELINE_CONFIG.read_text())
    return Settings(_env_file=None, **(values | overrides))


def success(action="register", hostname=HOSTNAME):
    return {"success": True, "hostname": hostname, "action": action, "error-codes": []}


async def verify_response(payload, *, settings=None, status=200, token="opaque-token", action="register"):
    def handler(request):
        return httpx.Response(status, json=payload)

    verifier = TurnstileVerifier(
        settings or configuration(), transport=httpx.MockTransport(handler)
    )
    await verifier.verify(token, action=action)


@pytest.mark.parametrize("mode", ["staging", "production"])
@pytest.mark.parametrize("secret", sorted(TURNSTILE_TEST_SECRET_KEYS))
def test_real_environments_reject_every_official_test_secret(mode, secret, monkeypatch):
    # Neither the app's existing test flag nor debug flag relaxes this boundary.
    monkeypatch.setenv("ELETTRA_TESTING", "1")
    with pytest.raises(ValidationError, match="test secret keys are forbidden"):
        app_settings(app={"name": "test", "version": "test", "debug": True}, turnstile={
            "mode": mode, "secret_key": secret, "allowed_hostnames": [HOSTNAME]
        })


@pytest.mark.parametrize("secret", sorted(TURNSTILE_TEST_SECRET_KEYS))
def test_local_mode_accepts_official_test_secrets(secret):
    assert configuration("local", secret_key=secret).secret_key.get_secret_value() == secret


def test_local_mode_rejects_real_secret():
    with pytest.raises(ValidationError, match="requires an official test secret"):
        configuration("local", secret_key=LIVE_SECRET)


@pytest.mark.parametrize("mode", ["staging", "production"])
def test_real_mode_requires_hostname(mode):
    with pytest.raises(ValidationError, match="ALLOWED_HOSTNAMES"):
        configuration(mode, allowed_hostnames=[])


@pytest.mark.parametrize("secret", ["", "  ", "short", "CHANGE_ME__a_long_placeholder_secret"])
def test_missing_or_placeholder_secrets_are_rejected(secret):
    with pytest.raises(ValidationError):
        configuration(secret_key=secret)


@pytest.mark.parametrize("hostname", [
    "http://example.com", "example.com:55558", "example.com/path", "*.example.com",
    "localhost", "127.0.0.1", "-bad.example.com", "bad_.example.com", "a..com",
])
def test_invalid_hostnames_are_rejected(hostname):
    with pytest.raises(ValidationError):
        configuration(allowed_hostnames=[hostname])


def test_hostname_normalization_and_exact_allowlist():
    settings = configuration(allowed_hostnames=[" Example.COM. ", "example.com"])
    assert settings.allowed_hostnames == ("example.com",)


@pytest.mark.parametrize("timeout", [0, -1, 31, "nan", "inf", "invalid"])
def test_invalid_timeout_is_rejected(timeout):
    with pytest.raises(ValidationError):
        configuration(timeout_seconds=timeout)


def test_missing_mode_defaults_to_production_rules():
    with pytest.raises(ValidationError, match="test secret keys are forbidden"):
        TurnstileSettings(secret_key=TEST_SECRET, allowed_hostnames=[HOSTNAME])


def test_unknown_mode_is_rejected():
    with pytest.raises(ValidationError):
        configuration(mode="disabled")


def test_secret_hidden_in_repr_and_validation_errors():
    assert LIVE_SECRET not in repr(configuration())
    assert LIVE_SECRET not in str(configuration().model_dump())
    assert LIVE_SECRET not in configuration().model_dump_json()
    with pytest.raises(ValidationError) as exc:
        app_settings(turnstile={"mode": "production", "secret_key": LIVE_SECRET})
    assert LIVE_SECRET not in str(exc.value)


def test_existing_configuration_can_load_before_routes_are_connected():
    assert app_settings().turnstile is None


def test_incomplete_declared_configuration_is_rejected():
    with pytest.raises(ValidationError):
        app_settings(turnstile={"mode": "local"})


def test_environment_overrides_nested_yaml(monkeypatch, tmp_path):
    values = yaml.safe_load(BASELINE_CONFIG.read_text())
    values["turnstile"] = {
        "mode": "production", "secret_key": LIVE_SECRET,
        "allowed_hostnames": [HOSTNAME], "timeout_seconds": 5,
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(values))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ELETTRA_CONFIG_FILE", str(path))
    monkeypatch.setenv("TURNSTILE_MODE", "local")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", TEST_SECRET)
    monkeypatch.setenv("TURNSTILE_ALLOWED_HOSTNAMES", "example.com, other.example.com")
    monkeypatch.setenv("TURNSTILE_TIMEOUT_SECONDS", "2.5")
    settings = get_settings().turnstile
    assert settings.mode == "local"
    assert settings.secret_key.get_secret_value() == TEST_SECRET
    assert settings.allowed_hostnames == ("example.com", "other.example.com")
    assert settings.timeout_seconds == 2.5


@pytest.mark.parametrize("key,value", [
    ("TURNSTILE_SECRET_KEY", ""), ("TURNSTILE_MODE", ""),
    ("TURNSTILE_TIMEOUT_SECONDS", "not-a-number"),
    ("TURNSTILE_ALLOWED_HOSTNAMES", ""),
])
def test_invalid_env_overrides_cannot_fall_back_to_yaml(key, value, monkeypatch, tmp_path, caplog):
    values = yaml.safe_load(BASELINE_CONFIG.read_text())
    values["turnstile"] = {
        "mode": "production", "secret_key": LIVE_SECRET, "allowed_hostnames": [HOSTNAME]
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(values))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ELETTRA_CONFIG_FILE", str(path))
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        get_settings()
    assert LIVE_SECRET not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["staging", "production"])
@pytest.mark.parametrize("action", ["register", "login"])
async def test_real_verification_sends_credentials_only_to_siteverify(mode, action):
    requests = []

    def handler(request):
        requests.append(request)
        assert str(request.url) == SITEVERIFY_URL
        assert request.method == "POST"
        assert parse_qs(request.content.decode()) == {
            "secret": [LIVE_SECRET], "response": ["opaque-token"]
        }
        assert request.extensions["timeout"]["read"] == 5.0
        return httpx.Response(200, json=success(action=action))

    await TurnstileVerifier(configuration(mode), transport=httpx.MockTransport(handler)).verify(
        "opaque-token", action=action
    )
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_local_dummy_response_does_not_require_action():
    await verify_response(
        {"success": True, "hostname": "example.com"},
        settings=configuration("local"), token=DUMMY_TOKEN,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("payload,token", [
    (success(), DUMMY_TOKEN), (success(hostname="example.com"), "real-token"),
])
async def test_local_mode_rejects_non_dummy_contract(payload, token):
    with pytest.raises(TurnstileVerificationError, match="captcha_invalid"):
        await verify_response(payload, token=token, settings=configuration("local"))


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    success(hostname="attacker.example"), success(hostname="child." + HOSTNAME),
    success(action="login"), {"success": True, "hostname": HOSTNAME},
    {"success": True, "action": "register"},
    {"success": True, "hostname": "example.com"},
])
async def test_real_mode_rejects_wrong_or_missing_hostname_and_action(payload):
    with pytest.raises(TurnstileVerificationError, match="captcha_invalid"):
        await verify_response(payload)


@pytest.mark.asyncio
async def test_real_hostname_comparison_is_case_insensitive():
    await verify_response(success(hostname=HOSTNAME.upper()))


@pytest.mark.asyncio
@pytest.mark.parametrize("token,code", [
    (None, "captcha_required"), ("", "captcha_required"),
    ("   ", "captcha_invalid"), ("x" * 2049, "captcha_invalid"), (42, "captcha_invalid"),
])
async def test_invalid_token_is_rejected_without_http(token, code):
    def unexpected_request(_):
        pytest.fail("Invalid input must not reach Cloudflare")

    with pytest.raises(TurnstileVerificationError, match=code):
        await TurnstileVerifier(configuration(), transport=httpx.MockTransport(unexpected_request)).verify(
            token, action="register"
        )


@pytest.mark.asyncio
async def test_token_length_boundary_is_accepted():
    await verify_response(success(), token="x" * 2048)


@pytest.mark.asyncio
async def test_unconfigured_verifier_never_bypasses_verification():
    with pytest.raises(TurnstileVerificationError, match="captcha_unavailable"):
        await TurnstileVerifier(None).verify("token", action="register")


@pytest.mark.asyncio
async def test_unsupported_action_is_rejected_before_http():
    with pytest.raises(ValueError, match="Unsupported"):
        await TurnstileVerifier(configuration()).verify("token", action="unknown")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 400])
@pytest.mark.parametrize("error,code", [
    ("missing-input-response", "captcha_invalid"),
    ("invalid-input-response", "captcha_invalid"),
    ("timeout-or-duplicate", "captcha_expired_or_duplicate"),
    ("missing-input-secret", "captcha_unavailable"),
    ("invalid-input-secret", "captcha_unavailable"),
    ("internal-error", "captcha_unavailable"),
    ("bad-request", "captcha_unavailable"),
    ("unknown-error", "captcha_unavailable"),
])
async def test_provider_rejections_have_stable_application_codes(status, error, code):
    with pytest.raises(TurnstileVerificationError, match=code) as exc:
        await verify_response({"success": False, "error-codes": [error]}, status=status)
    assert exc.value.code == code


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    None, [], "text", {}, {"success": "true"}, {"success": 1}, {"success": 0},
    {"success": False}, {"success": True, "error-codes": "bad"},
    {"success": False, "error-codes": [42]},
    success() | {"error-codes": ["internal-error"]},
])
async def test_malformed_or_conflicting_responses_fail_closed(payload):
    with pytest.raises(TurnstileVerificationError, match="captcha_unavailable"):
        await verify_response(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [301, 302, 401, 403, 429, 500, 503])
async def test_http_failures_never_follow_redirects_or_retry(status):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(status, json=success(), headers={"location": "https://attacker.example"})

    with pytest.raises(TurnstileVerificationError, match="captcha_unavailable"):
        await TurnstileVerifier(configuration(), transport=httpx.MockTransport(handler)).verify(
            "token", action="register"
        )
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_http_400_cannot_claim_success():
    with pytest.raises(TurnstileVerificationError, match="captcha_unavailable"):
        await verify_response(success(), status=400)


@pytest.mark.asyncio
async def test_non_json_response_and_provider_text_are_not_exposed(caplog):
    def handler(_):
        return httpx.Response(200, text=f"secret={LIVE_SECRET}; token=private-token")

    with pytest.raises(TurnstileVerificationError, match="captcha_unavailable") as exc:
        await TurnstileVerifier(configuration(), transport=httpx.MockTransport(handler)).verify(
            "private-token", action="register"
        )
    assert LIVE_SECRET not in str(exc.value) + caplog.text
    assert "private-token" not in str(exc.value) + caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError])
async def test_network_errors_fail_closed_without_exposing_credentials(error_type, caplog):
    def handler(request):
        raise error_type(f"{LIVE_SECRET}: private-token", request=request)

    with pytest.raises(TurnstileVerificationError, match="captcha_unavailable") as exc:
        await TurnstileVerifier(configuration(), transport=httpx.MockTransport(handler)).verify(
            "private-token", action="register"
        )
    assert LIVE_SECRET not in str(exc.value) + caplog.text
    assert "private-token" not in str(exc.value) + caplog.text


@pytest.mark.asyncio
async def test_entire_request_is_bounded_even_if_transport_does_not_timeout():
    cancelled = asyncio.Event()

    async def handler(_):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    with pytest.raises(TurnstileVerificationError, match="captcha_unavailable"):
        await TurnstileVerifier(
            configuration(timeout_seconds=0.02), transport=httpx.MockTransport(handler)
        ).verify("token", action="register")
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_caller_cancellation_propagates():
    async def handler(_):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await TurnstileVerifier(configuration(), transport=httpx.MockTransport(handler)).verify(
            "token", action="register"
        )
