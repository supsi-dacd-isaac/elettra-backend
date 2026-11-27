"""Shared query/cleanup retention policy; durations are deployment settings."""

from pydantic import BaseModel, ConfigDict, Field


class SupervisionSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    activity_retention_days: int = Field(180, gt=0, le=3650)
    security_retention_days: int = Field(30, gt=0, le=3650)
    ended_session_retention_days: int = Field(30, gt=0, le=3650)
