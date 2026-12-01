"""Bounded public agency reads; no database or authentication state."""

from ipaddress import ip_network

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PublicAgencySettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    requests_per_minute: int = Field(default=60, ge=1, le=600)
    max_client_keys: int = Field(default=4096, ge=1, le=65536)
    trusted_proxies: list[str] = Field(default_factory=list, max_length=32)
    cache_seconds: int = Field(default=3600, ge=1, le=86400)
    max_directory_rows: int = Field(default=5000, ge=1, le=20000)
    max_response_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=8 * 1024 * 1024)
    read_timeout_seconds: float = Field(default=3, gt=0, le=10, allow_inf_nan=False)

    @field_validator('trusted_proxies')
    @classmethod
    def explicit_proxy_networks(cls, values):
        networks = [ip_network(value, strict=False) for value in values]
        if any(network.prefixlen == 0 for network in networks):
            raise ValueError('Public agency forwarding requires explicit proxy addresses or networks')
        return [str(network) for network in networks]
