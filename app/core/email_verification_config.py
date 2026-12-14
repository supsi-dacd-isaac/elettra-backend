"""Verification configuration for the API and separate mail services."""
import json
import os
from types import SimpleNamespace

from pydantic import Field, SecretStr, model_validator

from app.core.password_recovery_config import (
    PasswordRecoverySettings, key_bytes, validate_recovery_secrets,
)

VERIFICATION_ENV_PATHS = {
    **{f'EMAIL_VERIFICATION_{name.upper()}': (name,) for name in (
        'enabled', 'accept_requests', 'mode', 'public_base_url', 'encryption_keys', 'binding_keys',
        'active_encryption_key', 'active_binding_key', 'worker_database_url',
        'maintenance_database_url', 'request_global_limit', 'confirm_global_limit',
        'request_cooldown_seconds',
    )},
    'VERIFICATION_MAIL_TRANSPORT': ('mail', 'transport'),
    **{f'VERIFICATION_SMTP_{name.upper()}': ('mail', name) for name in (
        'host', 'port', 'tls', 'sender', 'username', 'password', 'oauth_token',
    )},
}


class EmailVerificationSettings(PasswordRecoverySettings):
    """Independent verification flags and keys, with common mail and quota validation."""
    accept_requests: bool = True
    worker_database_url: SecretStr | None = Field(default=None, exclude=True, repr=False)
    maintenance_database_url: SecretStr | None = Field(default=None, exclude=True, repr=False)

    @model_validator(mode='after')
    def readiness(self):
        try:
            super().readiness()
            if self.enabled:
                self.validate_mail()
            return self
        except ValueError as error:
            raise ValueError(str(error).replace('Recovery', 'Verification').replace('recovery', 'verification')) from None


def consume_verification_environment(values):
    existing = values.get('email_verification') or {}
    if isinstance(existing, EmailVerificationSettings):
        existing = {**existing.model_dump(), 'encryption_keys': existing.encryption_keys,
                    'binding_keys': existing.binding_keys, 'mail': existing.mail,
                    'worker_database_url': existing.worker_database_url,
                    'maintenance_database_url': existing.maintenance_database_url}
    for key in list(values):
        path = VERIFICATION_ENV_PATHS.get(key.upper())
        if not path:
            continue
        raw = os.environ.get(key.upper(), values.pop(key))
        if path[-1] in {'encryption_keys', 'binding_keys'} and isinstance(raw, str):
            try:
                raw = json.loads(raw) if raw.strip() else {}
            except ValueError:
                raise ValueError('Verification keyrings must be JSON objects') from None
        if path[-1] in {'username', 'password', 'oauth_token', 'worker_database_url', 'maintenance_database_url'} and raw == '':
            raw = None
        if len(path) == 1:
            existing[path[0]] = raw
        else:
            mail = existing.get('mail') or {}
            if hasattr(mail, 'model_dump'):
                mail = {**mail.model_dump(), 'password': mail.password, 'oauth_token': mail.oauth_token}
            existing['mail'] = {**mail, path[-1]: raw}
    values['email_verification'] = existing
    return values


def validate_verification_secrets(root):
    config = root.email_verification
    if not config.enabled:
        return
    try:
        validate_recovery_secrets(SimpleNamespace(
            password_recovery=config, secret_key=root.secret_key,
            security_audit=getattr(root, 'security_audit', None),
        ))
    except RuntimeError:
        raise ValueError('Verification keys must be separate from authentication and audit secrets') from None
    recovery = getattr(root, 'password_recovery', None)
    if recovery is not None:
        recovery_keys = {key_bytes(key) for key in (*recovery.encryption_keys.values(), *recovery.binding_keys.values())}
        if any(key_bytes(key) in recovery_keys for key in (*config.encryption_keys.values(), *config.binding_keys.values())):
            raise ValueError('Verification and password recovery must use separate keys')

def validate_verification_api(root):
    cfg = root.email_verification
    if not cfg.enabled:
        return
    if not root.personal_workspaces_enabled:
        raise RuntimeError('Email verification requires personal workspaces')
    if cfg.accept_requests and getattr(root.turnstile, 'mode', None) != cfg.mode:
        raise RuntimeError('Email verification requests require matching Turnstile configuration')
