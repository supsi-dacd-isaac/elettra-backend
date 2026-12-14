"""Configuration checks shared by release preflight and service startup."""
import os
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BeforeValidator
from sqlalchemy.engine import make_url


def normalize_mode(value):
    # Preserve the internal value used by existing integration stacks.
    return "local" if value == "development" else value


EnvironmentMode = Annotated[Literal["local", "staging", "production"], BeforeValidator(normalize_mode)]


def staging_http_base_url():
    """An explicit private setting shared by both mail flows and their workers."""
    value = os.environ.get("ELETTRA_STAGING_HTTP_BASE_URL")
    if value is None:
        return None
    if os.environ.get("ELETTRA_DEPLOYMENT_ENV") != "staging":
        raise ValueError("ELETTRA_STAGING_HTTP_BASE_URL is allowed only in staging")
    # Require the literal URL used in the emails. Reject credentials, alternate
    # paths, percent escapes, query strings and fragments in the exception.
    if not re.fullmatch(r"http://[a-zA-Z0-9.-]+(?::[0-9]+)?/elettra/", value):
        raise ValueError("Invalid ELETTRA_STAGING_HTTP_BASE_URL")
    url = urlsplit(value)
    if url.hostname in {"localhost", "127.0.0.1"} or url.port == 0:
        raise ValueError("Invalid ELETTRA_STAGING_HTTP_BASE_URL")
    return value


def require_variables(*names):
    for name in names:
        if not os.environ.get(name, "").strip():
            raise ValueError(f"{name} is required")


def validate_deployment_environment(role):
    target = normalize_mode(os.environ.get("ELETTRA_DEPLOYMENT_ENV"))
    if target not in {"local", "staging", "production"}:
        raise ValueError("ELETTRA_DEPLOYMENT_ENV must select development, staging or production")
    require_variables("PASSWORD_RECOVERY_MODE", "PASSWORD_RECOVERY_ENABLED", "PASSWORD_RECOVERY_PUBLIC_BASE_URL",
                      "PASSWORD_RECOVERY_ENCRYPTION_KEYS", "PASSWORD_RECOVERY_ACTIVE_ENCRYPTION_KEY",
                      "PASSWORD_RECOVERY_BINDING_KEYS", "PASSWORD_RECOVERY_ACTIVE_BINDING_KEY")
    if normalize_mode(os.environ["PASSWORD_RECOVERY_MODE"]) != target:
        raise ValueError("PASSWORD_RECOVERY_MODE must match ELETTRA_DEPLOYMENT_ENV")
    if os.environ["PASSWORD_RECOVERY_ENABLED"].lower() != "true":
        raise ValueError("PASSWORD_RECOVERY_ENABLED must be true")
    if role == "api":
        require_variables("TURNSTILE_MODE", "TURNSTILE_SECRET_KEY")
        if normalize_mode(os.environ["TURNSTILE_MODE"]) != target:
            raise ValueError("TURNSTILE_MODE must match ELETTRA_DEPLOYMENT_ENV")
        if target != "local":
            require_variables("TURNSTILE_ALLOWED_HOSTNAMES")
        return
    if role != "worker":
        raise ValueError("Unknown deployment service")
    require_variables("PASSWORD_RECOVERY_WORKER_DATABASE_URL", "RECOVERY_MAIL_TRANSPORT",
                      "RECOVERY_SMTP_HOST", "RECOVERY_SMTP_PORT", "RECOVERY_SMTP_TLS", "RECOVERY_SMTP_SENDER")
    try:
        url = make_url(os.environ["PASSWORD_RECOVERY_WORKER_DATABASE_URL"])
        if url.drivername not in {"postgresql", "postgresql+asyncpg"}:
            raise ValueError
    except Exception:
        raise ValueError("PASSWORD_RECOVERY_WORKER_DATABASE_URL must select PostgreSQL") from None
    if target != "local":
        require_variables("RECOVERY_SMTP_USERNAME", "RECOVERY_SMTP_PASSWORD")
        if os.environ["RECOVERY_SMTP_TLS"] != "starttls":
            raise ValueError("RECOVERY_SMTP_TLS must be starttls")
    transport = "mailpit" if target == "local" else "smtp"
    if os.environ["RECOVERY_MAIL_TRANSPORT"] != transport:
        raise ValueError(f"RECOVERY_MAIL_TRANSPORT must be {transport}")


def check_release_settings(role, settings):
    from app.core.password_recovery_config import validate_recovery_api, validate_recovery_secrets

    if role == "worker":
        validate_recovery_secrets(settings)
        settings.password_recovery.validate_mail()
        return

    from app.core.config import validate_runtime_secrets
    from app.core.email_verification_config import validate_verification_api
    from app.core.security_audit_config import validate_security_audit_configuration

    validate_runtime_secrets(settings)
    validate_security_audit_configuration(settings)
    validate_recovery_api(settings)
    validate_verification_api(settings)
    hostname = urlsplit(settings.password_recovery.public_base_url).hostname
    if settings.turnstile.mode != "local" and hostname not in settings.turnstile.allowed_hostnames:
        raise ValueError("PASSWORD_RECOVERY_PUBLIC_BASE_URL hostname must match TURNSTILE_ALLOWED_HOSTNAMES")


def release_checks_enabled(configured_mode):
    # Images set the variable even when a deploy omitted the target. Source-only
    # utilities and the legacy explicit local stack retain their existing loader.
    if "ELETTRA_DEPLOYMENT_ENV" not in os.environ:
        return False
    return bool(os.environ["ELETTRA_DEPLOYMENT_ENV"]) or configured_mode != "local"
