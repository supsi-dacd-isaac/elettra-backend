"""Exercise the release checker with the same settings loader used in the image."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_support.release_environment import environment


ROOT = Path(__file__).resolve().parents[1]


def check(env, role):
    # The isolated image mounts the test interpreter's dependencies on PYTHONPATH.
    return subprocess.run([sys.executable, "-m", "scripts.check_release_config", role],
                          env={**env, "PATH": os.environ["PATH"],
                               "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                               "ELETTRA_CONFIG_FILE": str(ROOT / "config/elettra-config.image.yaml")},
                          cwd=ROOT, capture_output=True, text=True)


@pytest.mark.parametrize("role", ["api", "worker"])
@pytest.mark.parametrize("mode", ["development", "local", "staging", "production"])
def test_release_configuration(mode, role):
    result = check(environment(mode, role), role)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("role", "name", "value"), [
    ("api", "ELETTRA_DEPLOYMENT_ENV", ""), ("api", "TURNSTILE_MODE", "local"),
    ("api", "TURNSTILE_SECRET_KEY", ""), ("api", "TURNSTILE_ALLOWED_HOSTNAMES", "elsewhere.example"),
    ("api", "PASSWORD_RECOVERY_ENABLED", "false"), ("api", "PASSWORD_RECOVERY_MODE", "staging"),
    ("worker", "RECOVERY_SMTP_PASSWORD", ""), ("worker", "RECOVERY_SMTP_PORT", ""),
    ("worker", "RECOVERY_MAIL_TRANSPORT", "mailpit"), ("worker", "RECOVERY_SMTP_TLS", "implicit"),
    ("worker", "PASSWORD_RECOVERY_WORKER_DATABASE_URL", "invalid"),
])
def test_invalid_release_settings_report_name_without_value(role, name, value):
    env = environment("production", role)
    env[name] = value
    result = check(env, role)
    assert result.returncode != 0
    assert name in result.stderr
    assert "private-value-canary" not in result.stderr


STAGING_URL = "http://frontend.example:55558/elettra/"


@pytest.mark.parametrize("role", ["api", "worker"])
@pytest.mark.parametrize(("mode", "override", "url", "accepted"), [
    ("staging", STAGING_URL, STAGING_URL, True),
    ("staging", None, STAGING_URL, False),
    ("staging", STAGING_URL, STAGING_URL.replace("55558", "55559"), False),
    ("staging", STAGING_URL, STAGING_URL.replace("frontend.", "other."), False),
    ("production", None, STAGING_URL, False),
    ("production", STAGING_URL, STAGING_URL, False),
    ("production", STAGING_URL, "https://frontend.example/elettra/", False),
    ("development", STAGING_URL, "http://localhost/elettra/", False),
])
def test_staging_http_release_gate(role, mode, override, url, accepted):
    env = environment(mode, role)
    env["PASSWORD_RECOVERY_PUBLIC_BASE_URL"] = url
    if override is not None:
        env["ELETTRA_STAGING_HTTP_BASE_URL"] = override
    result = check(env, role)
    assert (result.returncode == 0) == accepted, result.stderr


@pytest.mark.parametrize("invalid", [
    "", "http://frontend.example:65536/elettra/", "http://user@frontend.example/elettra/",
    "http://frontend.example/elettra/?source=test", "http://frontend.example/elettra/#fragment",
    "http://localhost/elettra/",
])
def test_invalid_http_exception_is_rejected_even_with_https_links(monkeypatch, invalid):
    from app.core.deployment import staging_http_base_url

    monkeypatch.setenv("ELETTRA_DEPLOYMENT_ENV", "staging")
    monkeypatch.setenv("ELETTRA_STAGING_HTTP_BASE_URL", invalid)
    with pytest.raises(ValueError):
        staging_http_base_url()


def test_production_rejects_an_http_url_in_disabled_verification_settings():
    env = environment("production", "api")
    env["EMAIL_VERIFICATION_PUBLIC_BASE_URL"] = STAGING_URL
    assert check(env, "api").returncode != 0


def test_explicit_target_cannot_be_overridden_by_legacy_local_settings(monkeypatch):
    from app.core.deployment import release_checks_enabled

    monkeypatch.setenv("ELETTRA_DEPLOYMENT_ENV", "")
    assert release_checks_enabled(None)
    assert release_checks_enabled("staging")
    assert not release_checks_enabled("local")  # Existing development settings may come from YAML.
    monkeypatch.setenv("ELETTRA_DEPLOYMENT_ENV", "production")
    assert release_checks_enabled("local")
