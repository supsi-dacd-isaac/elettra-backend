"""Shared authentication budgets; no switch disables enforcement."""

from pydantic import BaseModel, ConfigDict, Field


class RequestLimitPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_seconds: int = Field(default=60, gt=0, le=86400)
    ip_limit: int = Field(default=60, gt=0, le=1000)
    account_limit: int = Field(default=20, gt=0, le=1000)
    pair_limit: int = Field(default=10, gt=0, le=1000)


class AuthCounterSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login: RequestLimitPolicy = Field(default_factory=RequestLimitPolicy)
    registration: RequestLimitPolicy = Field(default_factory=lambda: RequestLimitPolicy(
        window_seconds=3600, ip_limit=30, account_limit=5, pair_limit=5,
    ))
    email_check: RequestLimitPolicy = Field(default_factory=lambda: RequestLimitPolicy(pair_limit=20))
    failure_window_seconds: int = Field(default=600, gt=0, le=86400)
    login_failure_threshold: int = Field(default=3, gt=0, le=1000)
    cleanup_batch_size: int = Field(default=64, gt=0, le=1000)
    storage_timeout_seconds: float = Field(default=5, gt=0, le=30, allow_inf_nan=False)
