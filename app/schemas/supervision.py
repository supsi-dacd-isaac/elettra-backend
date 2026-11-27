"""Versioned, explicit supervision input and output contracts."""

from datetime import datetime
from typing import Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.schemas.pagination import ALLOWED_PAGE_SIZES, DEFAULT_PAGE_SIZE, PaginatedResponse


ContextSource = Literal['recorded', 'derived_current', 'unknown']
RunKind = Literal['prediction', 'optimization']
ResourceKind = Literal['bus-models', 'buses', 'depots', 'shifts', 'auxiliary-trips', 'gtfs-routes']
WorkKind = RunKind | ResourceKind | Literal['analysis']


class WindowFilters(BaseModel):
    model_config = ConfigDict(extra='forbid')
    from_: AwareDatetime | None = Field(None, alias='from')
    to: AwareDatetime | None = None


class PageFilters(WindowFilters):
    skip: int = Field(0, ge=0, le=9223372036854775807)
    limit: int = Field(DEFAULT_PAGE_SIZE, json_schema_extra={'enum': list(ALLOWED_PAGE_SIZES)})

    @field_validator('limit')
    @classmethod
    def allowed_page_size(cls, value):
        if value not in ALLOWED_PAGE_SIZES:
            raise ValueError('Allowed page sizes: 20, 50, 100')
        return value


class OverviewFilters(WindowFilters):
    agency_id: UUID | None = None


class IdentityFilters(PageFilters):
    agency_id: UUID | None = None
    q: str | None = Field(None, max_length=100)

    @field_validator('q')
    @classmethod
    def valid_search(cls, value):
        if value is not None and '\x00' in value:
            raise ValueError('Search cannot contain a null character.')
        return value


class SessionFilters(PageFilters):
    user_id: UUID | None = None
    agency_id: UUID | None = None
    status: Literal['valid', 'revoked', 'expired'] | None = None


class EventFilters(PageFilters):
    user_id: UUID | None = None
    actor_user_id: UUID | None = None
    agency_id: UUID | None = None
    actor_agency_id: UUID | None = None
    category: Literal['activity', 'security'] | None = None
    action: str | None = None
    resource_type: str | None = Field(None, max_length=100)
    resource_id: UUID | None = None
    operation_id: UUID | None = None


class WorkFilters(PageFilters):
    user_id: UUID | None = None
    agency_id: UUID | None = None
    agency_context_source: ContextSource | None = None


class RunFilters(WorkFilters):
    kind: RunKind | None = None
    status: Literal['pending', 'running', 'completed', 'failed'] | None = None
    operation_id: UUID | None = None


class NoFilters(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Coverage(BaseModel):
    available_from: datetime | None
    available_until: datetime
    complete: bool
    current_records_only: bool = False
    sampled: bool = False


class SupervisionMeta(BaseModel):
    schema_version: Literal[1] = 1
    generated_at: datetime
    audit_enabled_at: datetime | None
    activity_retained_from: datetime | None
    security_retained_from: datetime | None
    sessions_retained_from: datetime | None
    security_counts_are_sampled: Literal[True] = True
    coverage_complete_for_requested_window: bool
    coverage: dict[str, Coverage]


T = TypeVar('T')


class SupervisionPage(PaginatedResponse[T], Generic[T]):
    meta: SupervisionMeta


class AgencyContext(BaseModel):
    agency_id: UUID | None
    agency_name: str | None
    agency_context_source: ContextSource
    integrity_warnings: list[str] = Field(default_factory=list)


class UserSummary(BaseModel):
    id: UUID
    email: str
    full_name: str
    role: str
    agency_id: UUID
    agency_name: str
    created_at: datetime
    last_successful_login_at: datetime | None
    last_seen_at: datetime | None
    valid_session_count: int


class UserDetail(UserSummary):
    schema_version: Literal[1] = 1
    read_only: Literal[True] = True
    links: dict[str, str]
    meta: SupervisionMeta


class AgencySummary(BaseModel):
    id: UUID
    name: str
    timezone: str
    current_user_count: int
    current_work_counts: dict[str, int]


class SessionSummary(BaseModel):
    id: UUID
    user_id: UUID
    agency_id_at_login: UUID
    agency_name_at_login: str
    created_at: datetime
    expires_at: datetime
    last_seen_at: datetime
    ended_at: datetime | None
    end_reason: str | None
    status: Literal['valid', 'revoked', 'expired']


class EventSummary(BaseModel):
    id: UUID
    schema_version: Literal[1] = 1
    occurred_at: datetime
    recorded_at: datetime
    category: str
    action: str
    outcome: str
    actor_kind: str
    actor_user_id: UUID | None
    actor_role: str | None
    actor_agency_id: UUID | None
    actor_agency_name: str | None
    owner_user_id: UUID | None
    resource_agency_id: UUID | None
    resource_agency_name: str | None
    resource_type: str | None
    resource_id: UUID | None
    session_id: UUID | None
    request_id: UUID | None
    operation_id: UUID | None
    reason_code: str | None
    metadata: dict[str, Any]


class EventDetail(EventSummary):
    read_only: Literal[True] = True
    meta: SupervisionMeta


class WorkSummary(AgencyContext):
    id: UUID
    kind: WorkKind
    name: str | None
    owner_user_id: UUID | None
    created_at: datetime | None
    status: str | None
    operation_id: UUID | None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_seconds: float | None = None
    result_available: bool = False


class RelatedReference(BaseModel):
    kind: str
    id: UUID
    available: bool
    detail_url: str | None = None


class WorkDetail(WorkSummary):
    schema_version: Literal[1] = 1
    read_only: Literal[True] = True
    inputs: dict[str, Any]
    results: dict[str, Any] | None
    availability: Literal['available', 'not_computed', 'unavailable', 'not_applicable']
    references: list[RelatedReference]
    related_data: dict[str, Any] = Field(default_factory=dict)
    meta: SupervisionMeta


class AgencyDistribution(BaseModel):
    agency_id: UUID | None
    agency_name: str | None
    current_users: int = 0
    active_users_last_15_minutes: int = 0
    login_successes: int = 0
    prediction_runs: int = 0
    optimization_runs: int = 0
    simulation_submissions: int = 0


class Overview(BaseModel):
    from_: datetime = Field(alias='from')
    to: datetime
    active_users_last_15_minutes: int
    login_successes: int
    simulation_submissions: int
    security_rejections: int
    prediction_runs: dict[str, int]
    optimization_runs: dict[str, int]
    agency_distribution: list[AgencyDistribution]
    attribution_bases: dict[str, str]
    meta: SupervisionMeta
