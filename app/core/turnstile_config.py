"""Explicit configuration for local and real Cloudflare Turnstile verification."""

from ipaddress import ip_address
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


# Public credentials documented by Cloudflare, never real application secrets.
TURNSTILE_TEST_SECRET_KEYS = frozenset({
    "1x0000000000000000000000000000000AA",  # Accept dummy tokens.
    "2x0000000000000000000000000000000AA",  # Reject dummy tokens.
    "3x0000000000000000000000000000000AA",  # Report a spent token.
})


class TurnstileSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    mode: Literal["local", "staging", "production"] = "production"
    secret_key: SecretStr = Field(repr=False, min_length=32)
    allowed_hostnames: tuple[str, ...] = ()
    timeout_seconds: float = Field(default=5.0, gt=0, le=30, allow_inf_nan=False)

    @field_validator("secret_key", mode="before")
    @classmethod
    def normalize_secret(cls, value):
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if not isinstance(value, str) or not value.strip():
            raise ValueError("TURNSTILE_SECRET_KEY must be non-empty")
        if value.strip().upper().startswith("CHANGE_ME"):
            raise ValueError("TURNSTILE_SECRET_KEY must not be a placeholder")
        return value.strip()

    @field_validator("allowed_hostnames")
    @classmethod
    def normalize_hostnames(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = []
        for value in values:
            hostname = value.strip().lower().rstrip(".")
            labels = hostname.split(".")
            if len(hostname) > 253 or len(labels) < 2 or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in labels
            ):
                raise ValueError("Turnstile hostnames must be domain names without scheme, port or path")
            try:
                ip_address(hostname)
            except ValueError:
                pass
            else:
                raise ValueError("Turnstile hostnames must not be IP addresses")
            if hostname not in normalized:
                normalized.append(hostname)
        return tuple(normalized)

    @model_validator(mode="after")
    def validate_mode(self):
        is_test_secret = self.secret_key.get_secret_value() in TURNSTILE_TEST_SECRET_KEYS
        if self.mode == "local":
            if not is_test_secret:
                raise ValueError("Local Turnstile mode requires an official test secret key")
        else:
            if is_test_secret:
                raise ValueError("Turnstile test secret keys are forbidden in staging and production")
            if not self.allowed_hostnames:
                raise ValueError("TURNSTILE_ALLOWED_HOSTNAMES is required in staging and production")
        return self
