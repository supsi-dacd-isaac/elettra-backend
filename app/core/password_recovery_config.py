"""Opt-in recovery configuration; disabled deployments need no mail secrets."""
import base64
import os
from typing import Literal
from urllib.parse import urlsplit

from app.core.deployment import EnvironmentMode, staging_http_base_url

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from app.core.auth_counter_config import RequestLimitPolicy

RECOVERY_ENV_PATHS = {
    **{f'PASSWORD_RECOVERY_{name.upper()}': (name,) for name in
       ('enabled','mode','public_base_url','encryption_keys','binding_keys','active_encryption_key','active_binding_key','request_global_limit','confirm_global_limit','request_cooldown_seconds')},
    'RECOVERY_MAIL_TRANSPORT': ('mail','transport'),
    **{f'RECOVERY_SMTP_{name.upper()}': ('mail',name) for name in
       ('host','port','tls','sender','username','password','oauth_token')},
}
RECOVERY_ENV_PATHS.update({f'PASSWORD_RECOVERY_{kind.upper()}_{field.upper()}': (kind+'_limits',field)
    for kind in ('request','confirm') for field in ('window_seconds','ip_limit','account_limit','pair_limit')})


def consume_recovery_environment(values):
    import json, os
    existing=values.get('password_recovery') or {}
    if isinstance(existing,PasswordRecoverySettings):
        existing={**existing.model_dump(), 'encryption_keys':existing.encryption_keys,'binding_keys':existing.binding_keys,
                  'mail':existing.mail}
    for key in list(values):
        path=RECOVERY_ENV_PATHS.get(key.upper())
        if path:
            raw=values.pop(key);raw=os.environ.get(key.upper(),raw)
            if path[-1] in {'encryption_keys','binding_keys'} and isinstance(raw,str):
                try:raw=json.loads(raw) if raw.strip() else {}
                except ValueError:raise ValueError('Recovery keyrings must be JSON objects') from None
            if path[-1] in {'username','password','oauth_token'} and raw=='':raw=None
            if len(path)==1:existing[path[0]]=raw
            else:
                mail=existing.get(path[0]) or {}
                if isinstance(mail,RecoveryMailSettings):
                    mail={**mail.model_dump(),'password':mail.password,'oauth_token':mail.oauth_token}
                elif hasattr(mail,'model_dump'):mail=mail.model_dump()
                mail[path[1]]=raw;existing[path[0]]=mail
    values['password_recovery']=existing
    return values


def key_bytes(secret):
    try:
        value = base64.b64decode(secret.get_secret_value(), validate=True)
    except (ValueError, TypeError):
        raise ValueError('Recovery keys require base64-encoded 32 random bytes') from None
    if len(value) != 32 or len(set(value)) < 8:
        raise ValueError('Recovery keys require base64-encoded 32 random bytes')
    return value


class RecoveryMailSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    transport: Literal['mailpit', 'smtp'] = 'mailpit'
    host: str = Field(default='mailpit', min_length=1, max_length=253, pattern=r'^[A-Za-z0-9.:-]+$')
    port: int = Field(default=1025, ge=1, le=65535)
    tls: Literal['none', 'starttls', 'implicit'] = 'none'
    sender: str = 'elettra@supsi.ch'
    username: str | None = Field(default=None, max_length=254, repr=False)
    password: SecretStr | None = Field(default=None, exclude=True, repr=False, min_length=1)
    oauth_token: SecretStr | None = Field(default=None, exclude=True, repr=False, min_length=1)

    @field_validator('sender')
    @classmethod
    def sender_address(cls, value):
        if value != 'elettra@supsi.ch':
            raise ValueError('Recovery sender must be the authorized Elettra address')
        return value

    @model_validator(mode='after')
    def credentials(self):
        if self.username and any(char in self.username for char in '\r\n\x00\x01'):
            raise ValueError('Invalid SMTP identity')
        if self.password is not None and self.oauth_token is not None:
            raise ValueError('Choose SMTP password or OAuth2 authentication')
        if bool(self.username) != (self.password is not None or self.oauth_token is not None):
            raise ValueError('SMTP authentication requires both identity and credential')
        return self


class PasswordRecoverySettings(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    enabled: bool = False
    mode: EnvironmentMode = 'production'
    public_base_url: str = ''
    encryption_keys: dict[str, SecretStr] = Field(default_factory=dict, exclude=True, repr=False)
    binding_keys: dict[str, SecretStr] = Field(default_factory=dict, exclude=True, repr=False)
    active_encryption_key: str = ''
    active_binding_key: str = ''
    mail: RecoveryMailSettings = Field(default_factory=RecoveryMailSettings)
    request_limits: RequestLimitPolicy=Field(default_factory=lambda:RequestLimitPolicy(window_seconds=3600,ip_limit=20,account_limit=3,pair_limit=3))
    confirm_limits: RequestLimitPolicy=Field(default_factory=lambda:RequestLimitPolicy(window_seconds=900,ip_limit=30,account_limit=5,pair_limit=5))
    request_global_limit: int=Field(default=300,gt=0,le=1000)
    confirm_global_limit: int=Field(default=1000,gt=0,le=1000)
    request_cooldown_seconds: int=Field(default=60,gt=0,le=3600)

    @field_validator('encryption_keys', 'binding_keys')
    @classmethod
    def keys(cls, value):
        import re
        if len(value) > 8:
            raise ValueError('At most eight recovery key versions are supported')
        for version, secret in value.items():
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', version):
                raise ValueError('Invalid recovery key version')
            key_bytes(secret)
        return value

    @model_validator(mode='after')
    def readiness(self):
        staging_url = staging_http_base_url()
        deployment = os.environ.get('ELETTRA_DEPLOYMENT_ENV')
        if not self.enabled:
            if deployment == 'production' and self.public_base_url.lower().startswith('http:'):
                raise ValueError('Production recovery requires HTTPS')
            return self
        if deployment in {'staging', 'production'} and self.mode != deployment:
            raise ValueError('Recovery mode must match ELETTRA_DEPLOYMENT_ENV')
        if self.active_encryption_key not in self.encryption_keys or self.active_binding_key not in self.binding_keys:
            raise ValueError('Configure active recovery encryption and binding keys')
        keys = [key_bytes(k) for k in (*self.encryption_keys.values(), *self.binding_keys.values())]
        if len(set(keys)) != len(keys):
            raise ValueError('Recovery keys and purposes must be distinct')
        try:
            url = urlsplit(self.public_base_url)
            port = url.port
        except ValueError:
            raise ValueError('Configure a valid public Elettra base URL') from None
        if (url.username or url.password or url.query or url.fragment or not url.hostname
                or len(self.public_base_url) > 2048 or any(ord(c)<33 or c=='\\' for c in self.public_base_url)
                or not url.path.endswith('/elettra/')):
            raise ValueError('Configure the explicit public Elettra base URL')
        local = url.hostname in {'localhost', '127.0.0.1', '::1'}
        if self.mode == 'local':
            if not local or url.scheme not in {'http', 'https'}:
                raise ValueError('Development recovery requires a loopback frontend')
        elif local or (url.scheme != 'https' and self.public_base_url != staging_url):
            raise ValueError('Recovery requires HTTPS unless the exact staging HTTP URL is explicitly enabled')
        # The API needs the public URL and token keys. Only mail services need
        # transport settings, but always validate them when explicitly supplied.
        if 'mail' in self.model_fields_set:
            self.validate_mail()
        return self

    def validate_mail(self):
        if self.mode == 'local':
            if (self.mail.transport != 'mailpit' or self.mail.host not in {'mailpit', 'localhost', '127.0.0.1', '::1'}
                    or self.mail.tls != 'none' or self.mail.username):
                raise ValueError('Development requires Mailpit without external credentials')
        elif (self.mail.transport != 'smtp' or self.mail.tls == 'none'
              or self.mail.host in {'mailpit', 'localhost', '127.0.0.1', '::1'}):
            raise ValueError('Non-local recovery requires certificate-verified SMTP TLS')


def validate_recovery_secrets(settings):
    recovery = settings.password_recovery
    if not recovery.enabled:
        return
    existing = [settings.secret_key.encode()]
    if settings.security_audit:
        existing.append(settings.security_audit.hash_key.get_secret_value().encode())
    for secret in (*recovery.encryption_keys.values(), *recovery.binding_keys.values()):
        if key_bytes(secret) in existing or secret.get_secret_value().encode() in existing:
            raise RuntimeError('Recovery keys must be separate from authentication/audit secrets')


def validate_recovery_api(settings):
    validate_recovery_secrets(settings)
    if settings.password_recovery.enabled:
        captcha=getattr(settings,'turnstile',None)
        if captcha is None or captcha.mode!=settings.password_recovery.mode:
            raise RuntimeError('Password recovery requires Turnstile in the same environment mode')
