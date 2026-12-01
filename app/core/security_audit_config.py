"""Dedicated audit pseudonym key; never reuse the JWT signing secret."""

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
import socket


class SecurityAuditSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    hash_key: SecretStr = Field(repr=False, exclude=True)
    hash_key_version: str = Field(min_length=1, max_length=32, pattern=r'^[A-Za-z0-9_-]+$')
    replica_id: str = Field(default_factory=socket.gethostname, min_length=1, max_length=200)
    storage_timeout_seconds: float = Field(default=2, gt=0, le=5, allow_inf_nan=False)

    @field_validator('hash_key')
    @classmethod
    def strong_key(cls, value):
        key = value.get_secret_value()
        if len(key.strip()) < 32 or key.upper().startswith('CHANGE_ME'):
            raise ValueError('AUDIT_HASH_KEY requires a non-placeholder key of at least 32 characters')
        return value


def validate_security_audit_configuration(settings):
    if settings.security_audit is None:
        raise RuntimeError('Configure AUDIT_HASH_KEY and AUDIT_HASH_KEY_VERSION before startup.')
    if settings.security_audit.hash_key.get_secret_value() == settings.secret_key:
        raise RuntimeError('AUDIT_HASH_KEY must be different from APP_SECRET_KEY.')
