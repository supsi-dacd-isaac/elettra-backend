"""Read-only profile fields; public account-creation schemas remain agency-bound."""
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator


class UserIdentityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID | None
    email: str
    full_name: str
    role: str
    created_at: datetime

    @model_validator(mode='after')
    def require_ordinary_affiliation(self):
        if self.company_id is None and self.role != 'supervisor':
            raise ValueError('An ordinary identity requires an agency.')
        return self
