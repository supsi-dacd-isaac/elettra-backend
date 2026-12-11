from typing import Optional
import datetime
import decimal
import uuid

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Double, Enum, ForeignKeyConstraint, Index, Integer, LargeBinary, Numeric, PrimaryKeyConstraint, REAL, String, Text, UniqueConstraint, Uuid, VARCHAR, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.core.supervision_definitions import (
    AUDIT_ACTIONS, SECURITY_ACTIONS, SESSION_END_REASONS, STORED_ROLES,
    WORK_CONTEXT_CHECK, USER_AGENCY_CHECK, SESSION_AGENCY_CHECK,
    PROVENANCE_RESOURCE_KINDS, PROVENANCE_BASIS, sql_text_array,
)
from app.core.password_recovery_definitions import TOKEN_CHECKS, JOB_CHECKS

from app.core.email_verification_definitions import (
    EMAIL_VERIFICATION_ACCOUNTS_CHECKS,
    EMAIL_VERIFICATION_REQUESTS_CHECKS,
    EMAIL_VERIFICATION_JOBS_CHECKS,
    EMAIL_VERIFICATION_TOKENS_CHECKS,
)
from app.core.workspace_definitions import RESOURCE_TARGETS, LINK_IDENTITY_CHECK

class Base(DeclarativeBase):
    pass


class PersonalWorkspaces(Base):
    __tablename__ = 'personal_workspaces'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='personal_workspaces_pkey'),
        ForeignKeyConstraint(['owner_user_id'], ['users.id'], ondelete='CASCADE', name='personal_workspaces_owner_fkey'),
        ForeignKeyConstraint(['agency_id'], ['gtfs_agencies.id'], ondelete='RESTRICT', name='personal_workspaces_agency_fkey'),
        UniqueConstraint('owner_user_id','agency_id', name='personal_workspaces_owner_agency_key'),
        UniqueConstraint('id','owner_user_id', name='personal_workspaces_identity_key'),
        CheckConstraint('isfinite(created_at)', name='personal_workspaces_clock_check'),
        Index('personal_workspaces_agency_idx','agency_id','owner_user_id'),
        {'schema':'public'},
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, server_default=text('gen_random_uuid()'))
    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    agency_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))


class WorkspaceResourceLinks(Base):
    __tablename__ = 'workspace_resource_links'
    __table_args__ = (
        PrimaryKeyConstraint('resource_kind','resource_id', name='workspace_resource_links_pkey'),
        ForeignKeyConstraint(['workspace_id','owner_user_id'], ['public.personal_workspaces.id','public.personal_workspaces.owner_user_id'],
                             ondelete='CASCADE', name='workspace_resource_links_workspace_fkey'),
        *(ForeignKeyConstraint([kind+'_id'],[table+'.id'],ondelete='CASCADE',name='workspace_resource_links_'+kind+'_fkey')
          for kind,table in RESOURCE_TARGETS.items()),
        CheckConstraint(LINK_IDENTITY_CHECK, name='workspace_resource_links_identity_check'),
        CheckConstraint('isfinite(linked_at)', name='workspace_resource_links_clock_check'),
        Index('workspace_resource_links_workspace_idx','workspace_id','resource_kind','resource_id'),
        Index('workspace_resource_links_owner_idx','owner_user_id','resource_kind','resource_id'),
        *(Index('workspace_resource_links_'+kind+'_idx',kind+'_id',postgresql_where=text('('+kind+'_id IS NOT NULL)')) for kind in RESOURCE_TARGETS),
        {'schema':'public'},
    )
    resource_kind: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    linked_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    model_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    bus_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    depot_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    shift_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    prediction_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    optimization_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    analysis_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    revision_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    auxiliary_trip_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    private_stop_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)


class PersonalWorkspacePreferences(Base):
    __tablename__ = 'personal_workspace_preferences'
    __table_args__ = (
        PrimaryKeyConstraint('user_id', name='personal_workspace_preferences_pkey'),
        ForeignKeyConstraint(['workspace_id','user_id'], ['public.personal_workspaces.id','public.personal_workspaces.owner_user_id'],
                             ondelete='CASCADE',name='personal_workspace_preferences_workspace_fkey'),
        Index('personal_workspace_preferences_workspace_idx','workspace_id','user_id'),
        {'schema':'public'},
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)


class WorkspaceSchemaState(Base):
    __tablename__ = 'workspace_schema_state'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='workspace_schema_state_pkey'),
        CheckConstraint('id', name='workspace_schema_state_singleton_check'),
        CheckConstraint("schema_version = 1 AND phase = 'expansion'", name='workspace_schema_state_version_check'),
        CheckConstraint('isfinite(installed_at)', name='workspace_schema_state_clock_check'),
        {'schema':'public'},
    )
    id: Mapped[bool] = mapped_column(Boolean, server_default=text('true'))
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('1'))
    phase: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'expansion'::text"))
    installed_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))


class GtfsAgencies(Base):
    __tablename__ = 'gtfs_agencies'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='gtfs_agency_pkey'),
        UniqueConstraint('gtfs_agency_id', name='gtfs_agency_gtfs_agency_id_key')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    gtfs_agency_id: Mapped[str] = mapped_column(Text, nullable=False)
    agency_name: Mapped[str] = mapped_column(Text, nullable=False)
    agency_url: Mapped[str] = mapped_column(Text, nullable=False)
    agency_timezone: Mapped[str] = mapped_column(Text, nullable=False)
    agency_lang: Mapped[Optional[str]] = mapped_column(Text)
    agency_phone: Mapped[Optional[str]] = mapped_column(Text)
    agency_fare_url: Mapped[Optional[str]] = mapped_column(Text)
    agency_email: Mapped[Optional[str]] = mapped_column(Text)

    gtfs_routes: Mapped[list['GtfsRoutes']] = relationship('GtfsRoutes', back_populates='agency')
    users: Mapped[list['Users']] = relationship('Users', back_populates='company')


class GtfsCalendar(Base):
    __tablename__ = 'gtfs_calendar'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='gtfs_calendar_pkey'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    service_id: Mapped[str] = mapped_column(Text, nullable=False)
    monday: Mapped[int] = mapped_column(Integer, nullable=False)
    tuesday: Mapped[int] = mapped_column(Integer, nullable=False)
    wednesday: Mapped[int] = mapped_column(Integer, nullable=False)
    thursday: Mapped[int] = mapped_column(Integer, nullable=False)
    friday: Mapped[int] = mapped_column(Integer, nullable=False)
    saturday: Mapped[int] = mapped_column(Integer, nullable=False)
    sunday: Mapped[int] = mapped_column(Integer, nullable=False)
    start_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    end_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)

    gtfs_trips: Mapped[list['GtfsTrips']] = relationship('GtfsTrips', back_populates='service')


class GtfsStops(Base):
    __tablename__ = 'gtfs_stops'
    __table_args__ = (
        CheckConstraint("stop_lat IS NULL OR stop_lat >= '-90'::integer::double precision AND stop_lat <= 90::double precision", name='stop_lat_check'),
        CheckConstraint("stop_lon IS NULL OR stop_lon >= '-180'::integer::double precision AND stop_lon <= 180::double precision", name='stop_lon_check'),
        PrimaryKeyConstraint('id', name='gtfs_stops_pkey')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    stop_id: Mapped[str] = mapped_column(Text, nullable=False)
    stop_code: Mapped[Optional[str]] = mapped_column(Text)
    stop_name: Mapped[Optional[str]] = mapped_column(Text)
    stop_desc: Mapped[Optional[str]] = mapped_column(Text)
    stop_lat: Mapped[Optional[float]] = mapped_column(Double(53))
    stop_lon: Mapped[Optional[float]] = mapped_column(Double(53))
    zone_id: Mapped[Optional[str]] = mapped_column(Text)
    stop_url: Mapped[Optional[str]] = mapped_column(Text)
    location_type: Mapped[Optional[int]] = mapped_column(Integer)
    parent_station: Mapped[Optional[str]] = mapped_column(Text)
    stop_timezone: Mapped[Optional[str]] = mapped_column(Text)
    wheelchair_boarding: Mapped[Optional[int]] = mapped_column(Integer)
    platform_code: Mapped[Optional[str]] = mapped_column(Text)
    level_id: Mapped[Optional[str]] = mapped_column(Text)

    depots: Mapped[list['Depots']] = relationship('Depots', back_populates='stop')
    gtfs_stops_times: Mapped[list['GtfsStopsTimes']] = relationship('GtfsStopsTimes', back_populates='stop')


class HvacWeatherSnapshots(Base):
    __tablename__ = 'hvac_weather_snapshots'
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))


class WeatherTemperatureSeries(Base):
    __tablename__ = 'weather_temperature_series'
    __table_args__ = (
        CheckConstraint("status IN ('applied', 'superseded', 'rolled_back')", name='weather_temperature_series_status_check'),
        CheckConstraint('row_count = 8760', name='weather_temperature_series_row_count_check'),
        CheckConstraint('latitude >= -90 AND latitude <= 90', name='weather_temperature_series_latitude_check'),
        CheckConstraint('longitude >= -180 AND longitude <= 180', name='weather_temperature_series_longitude_check'),
        PrimaryKeyConstraint('id', name='weather_temperature_series_pkey'),
        Index(
            'weather_temperature_series_active_coordinate_udx',
            'latitude',
            'longitude',
            unique=True,
            postgresql_where=text("status = 'applied'"),
        ),
        Index('weather_temperature_series_coordinate_idx', 'latitude', 'longitude', 'generated_at'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    latitude: Mapped[decimal.Decimal] = mapped_column(Numeric(8, 5), nullable=False)
    longitude: Mapped[decimal.Decimal] = mapped_column(Numeric(9, 5), nullable=False)
    requested_latitude: Mapped[decimal.Decimal] = mapped_column(Numeric(8, 5), nullable=False)
    requested_longitude: Mapped[decimal.Decimal] = mapped_column(Numeric(9, 5), nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    openmeteo_model: Mapped[str] = mapped_column(Text, nullable=False)
    processing_version: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    pvgis_months_selected: Mapped[list] = mapped_column(JSONB, nullable=False)
    pvgis_metadata: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    openmeteo_metadata: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    generated_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))
    applied_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    rolled_back_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))


class WeatherTemperatureClusters(Base):
    __tablename__ = 'weather_temperature_clusters'
    __table_args__ = (
        ForeignKeyConstraint(['temperature_series_id'], ['weather_temperature_series.id'], ondelete='SET NULL', name='weather_temperature_clusters_series_id_fkey'),
        PrimaryKeyConstraint('id', name='weather_temperature_clusters_pkey'),
        UniqueConstraint('latitude', 'longitude', 'k', 'start_time', 'end_time', 'cluster_id',
                         name='uq_weather_temp_clusters_config_cluster'),
        Index('ix_weather_temp_clusters_config', 'latitude', 'longitude', 'k', 'start_time', 'end_time'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    latitude: Mapped[decimal.Decimal] = mapped_column(Numeric(8, 5), nullable=False)
    longitude: Mapped[decimal.Decimal] = mapped_column(Numeric(9, 5), nullable=False)
    k: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[str] = mapped_column(String(5), nullable=False)
    end_time: Mapped[str] = mapped_column(String(5), nullable=False)
    cluster_id: Mapped[int] = mapped_column(Integer, nullable=False)
    centroid_daily_avg_temp: Mapped[float] = mapped_column(REAL, nullable=False)
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False)
    temperature_series_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))


class WeatherMeasurements(Base):
    __tablename__ = 'weather_measurements'
    __table_args__ = (
        CheckConstraint("latitude >= '-90'::integer::numeric AND latitude <= 90::numeric", name='ck_lat_range'),
        CheckConstraint("longitude >= '-180'::integer::numeric AND longitude <= 180::numeric", name='ck_lon_range'),
        CheckConstraint('pressure > 0', name='weather_measurements_pressure_check'),
        CheckConstraint('relative_humidity >= 0::double precision AND relative_humidity <= 100::double precision', name='weather_measurements_relative_humidity_check'),
        CheckConstraint('wind_direction >= 0::double precision AND wind_direction < 360::double precision', name='weather_measurements_wind_direction_check'),
        CheckConstraint('wind_speed >= 0::double precision', name='weather_measurements_wind_speed_check'),
        PrimaryKeyConstraint('id', name='weather_measurements_pkey'),
        UniqueConstraint('time_utc', 'latitude', 'longitude', name='uq_weather_time_lat_lon'),
        Index('ix_weather_lat_lon', 'latitude', 'longitude'),
        Index('ix_weather_time_brin', 'time_utc')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    time_utc: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    latitude: Mapped[decimal.Decimal] = mapped_column(Numeric(8, 5), nullable=False)
    longitude: Mapped[decimal.Decimal] = mapped_column(Numeric(9, 5), nullable=False)
    temp_air: Mapped[Optional[float]] = mapped_column(REAL)
    temp_air_original: Mapped[Optional[float]] = mapped_column(REAL)
    relative_humidity: Mapped[Optional[float]] = mapped_column(REAL)
    ghi: Mapped[Optional[float]] = mapped_column(REAL)
    dni: Mapped[Optional[float]] = mapped_column(REAL)
    dhi: Mapped[Optional[float]] = mapped_column(REAL)
    ir_h: Mapped[Optional[float]] = mapped_column(REAL)
    wind_speed: Mapped[Optional[float]] = mapped_column(REAL)
    wind_direction: Mapped[Optional[float]] = mapped_column(REAL)
    pressure: Mapped[Optional[int]] = mapped_column(Integer)


class GtfsRoutes(Base):
    __tablename__ = 'gtfs_routes'
    __table_args__ = (
        ForeignKeyConstraint(['agency_id'], ['gtfs_agencies.id'], name='gtfs_routes_agency_id_fkey'),
        PrimaryKeyConstraint('id', name='gtfs_routes_pkey')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    route_id: Mapped[str] = mapped_column(Text, nullable=False)
    agency_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    gtfs_file_date: Mapped[datetime.date] = mapped_column(Date, nullable=False, server_default=text("'2025-04-14'::date"))
    gtfs_year: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('2025'))
    route_short_name: Mapped[Optional[str]] = mapped_column(Text)
    route_long_name: Mapped[Optional[str]] = mapped_column(Text)
    route_desc: Mapped[Optional[str]] = mapped_column(Text)
    route_type: Mapped[Optional[int]] = mapped_column(Integer)
    route_url: Mapped[Optional[str]] = mapped_column(Text)
    route_color: Mapped[Optional[str]] = mapped_column(Text)
    route_text_color: Mapped[Optional[str]] = mapped_column(Text)
    route_sort_order: Mapped[Optional[int]] = mapped_column(Integer)
    continuous_pickup: Mapped[Optional[int]] = mapped_column(Integer)
    continuous_drop_off: Mapped[Optional[int]] = mapped_column(Integer)

    agency: Mapped['GtfsAgencies'] = relationship('GtfsAgencies', back_populates='gtfs_routes')
    gtfs_trips: Mapped[list['GtfsTrips']] = relationship('GtfsTrips', back_populates='route')
    variants: Mapped[list['Variants']] = relationship('Variants', back_populates='route')


class AuthAttemptCounters(Base):
    __tablename__ = 'auth_attempt_counters'
    __table_args__ = (
        CheckConstraint("key_hash ~ '^[0-9a-f]{64}$'", name='auth_attempt_counters_key_hash_check'),
        CheckConstraint('cardinality(events) <= 1000', name='auth_attempt_counters_events_check'),
        Index('auth_attempt_counters_expires_at_idx', 'expires_at'),
        {'schema': 'public'},
    )

    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    events: Mapped[list[datetime.datetime]] = mapped_column(
        ARRAY(DateTime(timezone=True)), nullable=False, server_default=text("'{}'::timestamptz[]"),
    )
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SupervisionState(Base):
    __tablename__ = 'supervision_state'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='supervision_state_pkey'),
        CheckConstraint('id', name='supervision_state_singleton_check'),
        CheckConstraint('schema_version = 1', name='supervision_state_version_check'),
        CheckConstraint('activated_at IS NULL OR activated_at >= installed_at', name='supervision_state_activation_check'),
        {'schema': 'public'},
    )

    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default=text('true'))
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('1'))
    installed_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    activated_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    activity_history_from: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    security_history_from: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    sessions_history_from: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))


class AuthSessions(Base):
    """Login snapshots intentionally survive deletion of users and agencies."""

    __tablename__ = 'auth_sessions'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='auth_sessions_pkey'),
        CheckConstraint('agency_name_at_login IS NULL OR char_length(btrim(agency_name_at_login)) > 0', name='auth_sessions_agency_name_check'),
        CheckConstraint(SESSION_AGENCY_CHECK, name='auth_sessions_agency_context_check'),
        CheckConstraint(f'role_at_login IS NULL OR role_at_login = ANY ({sql_text_array(STORED_ROLES)})', name='auth_sessions_role_check'),
        CheckConstraint('expires_at > created_at', name='auth_sessions_expiry_check'),
        CheckConstraint('last_seen_at >= created_at AND last_seen_at <= expires_at', name='auth_sessions_seen_check'),
        CheckConstraint(
            '(ended_at IS NULL AND end_reason IS NULL) OR '
            '(ended_at IS NOT NULL AND ended_at >= created_at AND end_reason IS NOT NULL '
            f'AND end_reason = ANY ({sql_text_array(SESSION_END_REASONS)}))',
            name='auth_sessions_end_check',
        ),
        Index('auth_sessions_user_created_idx', 'user_id', text('created_at DESC'), text('id DESC')),
        Index('auth_sessions_agency_created_idx', 'agency_id_at_login', text('created_at DESC'), text('id DESC')),
        Index('auth_sessions_active_seen_idx', 'user_id', text('last_seen_at DESC'), postgresql_where=text('ended_at IS NULL')),
        Index('auth_sessions_expiry_idx', 'expires_at'),
        Index('auth_sessions_retention_idx', text('LEAST(expires_at, ended_at)')),
        {'schema': 'public'},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    agency_id_at_login: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    agency_name_at_login: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    role_at_login: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    last_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    ended_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    end_reason: Mapped[Optional[str]] = mapped_column(String(32))


class SupervisionAgencyProvenance(Base):
    """Operator-captured legacy attribution; independent of audit retention/FKs."""

    __tablename__ = 'supervision_agency_provenance'
    __table_args__ = (
        PrimaryKeyConstraint('resource_kind', 'resource_id', name='supervision_agency_provenance_pkey'),
        CheckConstraint(f'resource_kind = ANY ({sql_text_array(PROVENANCE_RESOURCE_KINDS)})', name='supervision_agency_provenance_kind_check'),
        CheckConstraint('char_length(btrim(agency_name)) > 0', name='supervision_agency_provenance_name_check'),
        CheckConstraint(f"basis = '{PROVENANCE_BASIS}'", name='supervision_agency_provenance_basis_check'),
        Index('supervision_agency_provenance_owner_idx', 'owner_user_id', 'resource_kind', 'resource_id'),
        Index('supervision_agency_provenance_operation_idx', 'operation_id'),
        {'schema': 'public'},
    )

    resource_kind: Mapped[str] = mapped_column(Text, nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    agency_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    agency_name: Mapped[str] = mapped_column(String(500), nullable=False)
    operation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    captured_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    basis: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'owner_affiliation_before_global_scope'"))


class AuditEvents(Base):
    """No FK or ORM cascade may erase historical identities or resource IDs."""

    __tablename__ = 'audit_events'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='audit_events_pkey'),
        UniqueConstraint('deduplication_key', name='audit_events_deduplication_key_key'),
        CheckConstraint('schema_version = 1', name='audit_events_version_check'),
        CheckConstraint("category = ANY (ARRAY['activity'::text, 'security'::text])", name='audit_events_category_check'),
        CheckConstraint(f'action = ANY ({sql_text_array(AUDIT_ACTIONS)})', name='audit_events_action_check'),
        CheckConstraint(f"(category = 'security') = (action = ANY ({sql_text_array(SECURITY_ACTIONS)}))", name='audit_events_action_category_check'),
        CheckConstraint("outcome = ANY (ARRAY['succeeded'::text, 'failed'::text, 'denied'::text])", name='audit_events_outcome_check'),
        CheckConstraint(
            "(actor_kind = 'user' AND actor_user_id IS NOT NULL AND actor_role IS NOT NULL "
            f'AND actor_role = ANY ({sql_text_array(STORED_ROLES)})) OR '
            "(actor_kind = ANY (ARRAY['anonymous'::text, 'system'::text]) AND actor_user_id IS NULL "
            'AND actor_role IS NULL AND actor_agency_id IS NULL AND actor_agency_name IS NULL AND session_id IS NULL)',
            name='audit_events_actor_check',
        ),
        CheckConstraint('(actor_agency_id IS NULL) = (actor_agency_name IS NULL)', name='audit_events_actor_agency_check'),
        CheckConstraint('(resource_agency_id IS NULL) = (resource_agency_name IS NULL)', name='audit_events_resource_agency_check'),
        CheckConstraint("jsonb_typeof(metadata) = 'object' AND octet_length(metadata::text) <= 8192", name='audit_events_metadata_check'),
        CheckConstraint("subject_hash IS NULL OR subject_hash ~ '^[0-9a-f]{64}$'", name='audit_events_subject_hash_check'),
        CheckConstraint("ip_hash IS NULL OR ip_hash ~ '^[0-9a-f]{64}$'", name='audit_events_ip_hash_check'),
        CheckConstraint(
            '((subject_hash IS NOT NULL OR ip_hash IS NOT NULL) AND hash_key_version IS NOT NULL AND char_length(btrim(hash_key_version)) > 0) '
            'OR (subject_hash IS NULL AND ip_hash IS NULL AND hash_key_version IS NULL)',
            name='audit_events_hash_version_check',
        ),
        CheckConstraint('char_length(btrim(deduplication_key)) > 0', name='audit_events_deduplication_check'),
        Index('audit_events_occurred_idx', text('occurred_at DESC'), text('id DESC')),
        Index('audit_events_actor_idx', 'actor_user_id', text('occurred_at DESC'), text('id DESC')),
        Index('audit_events_owner_idx', 'owner_user_id', text('occurred_at DESC'), text('id DESC')),
        Index('audit_events_agency_idx', 'resource_agency_id', text('occurred_at DESC'), text('id DESC')),
        Index('audit_events_actor_agency_idx', 'actor_agency_id', text('occurred_at DESC'), text('id DESC')),
        Index('audit_events_resource_idx', 'resource_type', 'resource_id', text('occurred_at DESC'), text('id DESC')),
        Index('audit_events_session_idx', 'session_id', text('occurred_at DESC'), text('id DESC')),
        Index('audit_events_operation_idx', 'operation_id', text('occurred_at DESC'), text('id DESC')),
        Index('audit_events_retention_idx', 'category', 'occurred_at'),
        {'schema': 'public'},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('1'))
    occurred_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    recorded_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    actor_role: Mapped[Optional[str]] = mapped_column(String(16))
    actor_agency_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    actor_agency_name: Mapped[Optional[str]] = mapped_column(String(500))
    owner_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    resource_agency_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    resource_agency_name: Mapped[Optional[str]] = mapped_column(String(500))
    resource_type: Mapped[Optional[str]] = mapped_column(String(64))
    resource_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    session_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    request_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    operation_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    reason_code: Mapped[Optional[str]] = mapped_column(String(100))
    event_metadata: Mapped[dict] = mapped_column('metadata', JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    subject_hash: Mapped[Optional[str]] = mapped_column(String(64))
    ip_hash: Mapped[Optional[str]] = mapped_column(String(64))
    hash_key_version: Mapped[Optional[str]] = mapped_column(String(32))
    deduplication_key: Mapped[str] = mapped_column(String(200), nullable=False)


class PasswordRecoveryJobs(Base):
    """Encrypted outbox; unknown-address requests may have no user snapshot."""

    __tablename__ = 'password_recovery_jobs'
    __table_args__ = (
        *(CheckConstraint(expression, name=name) for name, expression in JOB_CHECKS.items()),
        PrimaryKeyConstraint('id', name='password_recovery_jobs_pkey'),
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE', name='password_recovery_jobs_user_fkey'),
        UniqueConstraint('id', 'user_id', 'purpose', 'created_at', 'expires_at', name='password_recovery_jobs_context_key'),
        Index('password_recovery_jobs_ready_idx', 'next_attempt_at', 'created_at', 'id', postgresql_where=text("(state = ANY (ARRAY['queued'::text, 'retry'::text]))")),
        Index('password_recovery_jobs_lease_idx', 'lease_expires_at', 'id', postgresql_where=text("(state = 'processing'::text)")),
        Index('password_recovery_jobs_user_idx', 'user_id', 'id', postgresql_where=text('(completed_at IS NULL)')),
        Index('password_recovery_jobs_expiry_idx', 'expires_at', 'id'),
        Index('password_recovery_jobs_completed_idx', 'completed_at', 'id', postgresql_where=text('(completed_at IS NOT NULL)')),
        {'schema': 'public'},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'::text"))
    payload_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
    payload_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
    encryption_key_version: Mapped[Optional[str]] = mapped_column(String(32))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('0'))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    next_attempt_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    prepared_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    lease_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    lease_started_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    lease_expires_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    completed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))


class PasswordResetTokens(Base):
    """Only SHA-256 digests and credential bindings, never a reset secret."""

    __tablename__ = 'password_reset_tokens'
    __table_args__ = (
        *(CheckConstraint(expression, name=name) for name, expression in TOKEN_CHECKS.items()),
        PrimaryKeyConstraint('id', name='password_reset_tokens_pkey'),
        UniqueConstraint('token_hash', name='password_reset_tokens_hash_key'),
        UniqueConstraint('job_id', name='password_reset_tokens_job_key'),
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE', name='password_reset_tokens_user_fkey'),
        ForeignKeyConstraint(['job_id', 'user_id', 'purpose', 'created_at', 'expires_at'],
                             ['public.password_recovery_jobs.' + field for field in ('id', 'user_id', 'purpose', 'created_at', 'expires_at')],
                             ondelete='CASCADE', name='password_reset_tokens_job_context_fkey'),
        Index('password_reset_tokens_user_idx', 'user_id', 'id', postgresql_where=text('((consumed_at IS NULL) AND (invalidated_at IS NULL))')),
        Index('password_reset_tokens_expiry_idx', 'expires_at', 'id'),
        Index('password_reset_tokens_retention_idx', text('LEAST(expires_at, consumed_at, invalidated_at)'), 'id'),
        {'schema': 'public'},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'reset_link'::text"))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    credential_binding: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    binding_key_version: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    consumed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    invalidated_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))


class Users(Base):
    __tablename__ = 'users'
    __table_args__ = (
        CheckConstraint(f'role = ANY ({sql_text_array(STORED_ROLES)})', name='users_role_check'),
        CheckConstraint(USER_AGENCY_CHECK, name='users_agency_check'),
        ForeignKeyConstraint(['company_id'], ['gtfs_agencies.id'], ondelete='RESTRICT', name='users_initial_agency_fkey'),
        PrimaryKeyConstraint('id', name='users_pkey'),
        UniqueConstraint('email', name='users_email_key')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    company_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))

    company: Mapped[Optional['GtfsAgencies']] = relationship('GtfsAgencies', back_populates='users')
    buses_models: Mapped[list['BusesModels']] = relationship('BusesModels', back_populates='user')
    depots: Mapped[list['Depots']] = relationship('Depots', back_populates='user')
    buses: Mapped[list['Buses']] = relationship('Buses', back_populates='user')
    prediction_runs: Mapped[list['PredictionRuns']] = relationship('PredictionRuns', back_populates='user')


class BusesModels(Base):
    __tablename__ = 'buses_models'
    __table_args__ = (
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE', name='buses_models_users_fk'),
        PrimaryKeyConstraint('id', name='buses_models_pkey'),
        UniqueConstraint('name', 'user_id', name='user_buses_models_name_unique')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    specs: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    manufacturer: Mapped[Optional[str]] = mapped_column(Text)
    description: Mapped[Optional[str]] = mapped_column(String)

    user: Mapped['Users'] = relationship('Users', back_populates='buses_models')
    buses: Mapped[list['Buses']] = relationship('Buses', back_populates='bus_model')
    prediction_runs: Mapped[list['PredictionRuns']] = relationship('PredictionRuns', back_populates='bus_model', passive_deletes=True)


class Depots(Base):
    __tablename__ = 'depots'
    __table_args__ = (
        ForeignKeyConstraint(['stop_id'], ['gtfs_stops.id'], ondelete='CASCADE', onupdate='CASCADE', name='depots_gtfs_stops_fk'),
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE', name='depots_users_fk'),
        PrimaryKeyConstraint('id', name='depots_pkey'),
        Index('depots_agency_id_idx', 'user_id')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[Optional[str]] = mapped_column(Text)
    features: Mapped[Optional[dict]] = mapped_column(JSONB)
    stop_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)

    stop: Mapped[Optional['GtfsStops']] = relationship('GtfsStops', back_populates='depots')
    user: Mapped['Users'] = relationship('Users', back_populates='depots')


class GtfsTrips(Base):
    __tablename__ = 'gtfs_trips'
    __table_args__ = (
        ForeignKeyConstraint(['route_id'], ['gtfs_routes.id'], name='gtfs_trips_route_id_fkey'),
        ForeignKeyConstraint(['service_id'], ['gtfs_calendar.id'], name='gtfs_trips_service_fk'),
        PrimaryKeyConstraint('id', name='gtfs_trips_pkey'),
        Index('gtfs_trips_trip_id_udx', 'trip_id', unique=True),
        Index('gtfs_trips_route_id_idx', 'route_id'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    route_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    service_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    gtfs_service_id: Mapped[str] = mapped_column(Text, nullable=False)
    trip_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Enum('gtfs', 'depot', 'school', 'service', 'other', 'transfer', name='trip_status'), nullable=False, server_default=text("'gtfs'::trip_status"))
    trip_headsign: Mapped[Optional[str]] = mapped_column(Text)
    trip_short_name: Mapped[Optional[str]] = mapped_column(Text)
    direction_id: Mapped[Optional[int]] = mapped_column(Integer)
    block_id: Mapped[Optional[str]] = mapped_column(Text)
    shape_id: Mapped[Optional[str]] = mapped_column(Text)
    wheelchair_accessible: Mapped[Optional[int]] = mapped_column(Integer)
    bikes_allowed: Mapped[Optional[int]] = mapped_column(Integer)
    start_stop_name: Mapped[Optional[str]] = mapped_column(String)
    end_stop_name: Mapped[Optional[str]] = mapped_column(String)
    departure_time: Mapped[Optional[str]] = mapped_column(String)
    arrival_time: Mapped[Optional[str]] = mapped_column(String)

    route: Mapped['GtfsRoutes'] = relationship('GtfsRoutes', back_populates='gtfs_trips')
    service: Mapped['GtfsCalendar'] = relationship('GtfsCalendar', back_populates='gtfs_trips')
    gtfs_stops_times: Mapped[list['GtfsStopsTimes']] = relationship('GtfsStopsTimes', back_populates='trip')
    shifts_structures: Mapped[list['ShiftsStructures']] = relationship('ShiftsStructures', back_populates='trip')
    elevation_profile_job: Mapped[Optional['ElevationProfileJobs']] = relationship(
        'ElevationProfileJobs',
        back_populates='trip',
        uselist=False,
        passive_deletes=True,
    )


class ElevationProfileJobs(Base):
    __tablename__ = 'elevation_profile_jobs'
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'succeeded', 'failed')",
            name='elevation_profile_jobs_status_check',
        ),
        CheckConstraint('attempts >= 0', name='elevation_profile_jobs_attempts_check'),
        ForeignKeyConstraint(
            ['trip_id'],
            ['gtfs_trips.id'],
            ondelete='CASCADE',
            name='elevation_profile_jobs_trip_id_fkey',
        ),
        PrimaryKeyConstraint('id', name='elevation_profile_jobs_pkey'),
        UniqueConstraint('trip_id', name='elevation_profile_jobs_trip_id_key'),
        Index('elevation_profile_jobs_status_available_at_idx', 'status', 'available_at'),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text('gen_random_uuid()')
    )
    trip_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'::text")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('0'))
    available_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(True), nullable=False, server_default=text('now()')
    )
    lease_expires_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    worker_id: Mapped[Optional[str]] = mapped_column(Text)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    algorithm_version: Mapped[Optional[str]] = mapped_column(Text)
    roads_release: Mapped[Optional[str]] = mapped_column(Text)
    output_object_name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(True), nullable=False, server_default=text('now()')
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(True), nullable=False, server_default=text('now()')
    )
    completed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))

    trip: Mapped['GtfsTrips'] = relationship('GtfsTrips', back_populates='elevation_profile_job')


class ElevationProfileCleanupJobs(Base):
    """Durable outbox row that survives deletion of its former owning trip."""

    __tablename__ = 'elevation_profile_cleanup_jobs'
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'succeeded', 'failed')",
            name='elevation_profile_cleanup_jobs_status_check',
        ),
        CheckConstraint(
            'attempts >= 0',
            name='elevation_profile_cleanup_jobs_attempts_check',
        ),
        PrimaryKeyConstraint('id', name='elevation_profile_cleanup_jobs_pkey'),
        UniqueConstraint('trip_id', name='elevation_profile_cleanup_jobs_trip_id_key'),
        Index(
            'elevation_profile_cleanup_jobs_status_available_at_idx',
            'status',
            'available_at',
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text('gen_random_uuid()')
    )
    # Deliberately no FK: the outbox must outlive the deleted gtfs_trips row.
    trip_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'::text")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('0'))
    available_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(True), nullable=False, server_default=text('now()')
    )
    lease_expires_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    worker_id: Mapped[Optional[str]] = mapped_column(Text)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(True), nullable=False, server_default=text('now()')
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(True), nullable=False, server_default=text('now()')
    )
    completed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))


class Variants(Base):
    __tablename__ = 'variants'
    __table_args__ = (
        CheckConstraint('variant_num > 0', name='variants_variant_num_check'),
        ForeignKeyConstraint(['route_id'], ['gtfs_routes.id'], ondelete='CASCADE', name='variants_gtfs_routes_id_fkey'),
        PrimaryKeyConstraint('id', name='variants_pkey'),
        UniqueConstraint('route_id', 'variant_num', name='variants_route_variant_key'),
        Index('variants_route_id_idx', 'route_id')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    route_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    variant_num: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))
    shape_id: Mapped[str] = mapped_column(String, nullable=False)

    route: Mapped['GtfsRoutes'] = relationship('GtfsRoutes', back_populates='variants')


class Buses(Base):
    __tablename__ = 'buses'
    __table_args__ = (
        ForeignKeyConstraint(['bus_model_id'], ['buses_models.id'], ondelete='RESTRICT', onupdate='CASCADE', name='buses_bus_model_id_fkey'),
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE', name='buses_users_fk'),
        PrimaryKeyConstraint('id', name='buses_pkey'),
        UniqueConstraint('user_id', 'name', name='bus_name_user_id_unique'),
        Index('idx_buses_bus_model_id', 'bus_model_id')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    specs: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    bus_model_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)

    bus_model: Mapped[Optional['BusesModels']] = relationship('BusesModels', back_populates='buses')
    user: Mapped['Users'] = relationship('Users', back_populates='buses')
    shifts: Mapped[list['Shifts']] = relationship('Shifts', back_populates='bus')


class GtfsStopsTimes(Base):
    __tablename__ = 'gtfs_stops_times'
    __table_args__ = (
        ForeignKeyConstraint(['stop_id'], ['gtfs_stops.id'], name='gtfs_stops_times_stop_id_fkey'),
        ForeignKeyConstraint(['trip_id'], ['gtfs_trips.id'], name='gtfs_stops_times_trip_id_fkey'),
        PrimaryKeyConstraint('id', name='gtfs_stops_times_pkey'),
        Index('gtfs_stops_times_trip_seq_udx', 'trip_id', 'stop_sequence', unique=True)
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    trip_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    stop_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    arrival_time: Mapped[Optional[str]] = mapped_column(Text)
    departure_time: Mapped[Optional[str]] = mapped_column(Text)
    stop_sequence: Mapped[Optional[int]] = mapped_column(Integer)
    stop_headsign: Mapped[Optional[str]] = mapped_column(Text)
    pickup_type: Mapped[Optional[int]] = mapped_column(Integer)
    drop_off_type: Mapped[Optional[int]] = mapped_column(Integer)
    shape_dist_traveled: Mapped[Optional[float]] = mapped_column(Double(53))
    timepoint: Mapped[Optional[int]] = mapped_column(Integer)
    continuous_pickup: Mapped[Optional[int]] = mapped_column(Integer)
    continuous_drop_off: Mapped[Optional[int]] = mapped_column(Integer)

    stop: Mapped['GtfsStops'] = relationship('GtfsStops', back_populates='gtfs_stops_times')
    trip: Mapped['GtfsTrips'] = relationship('GtfsTrips', back_populates='gtfs_stops_times')


class PredictionRuns(Base):
    __tablename__ = 'prediction_runs'
    __table_args__ = (
        CheckConstraint(
            "prediction_stack IN ('legacy', 'vecto-g2', 'vecto-g3', 'vecto-g0-transfer')",
            name='prediction_runs_prediction_stack_check',
        ),
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL', name='prediction_runs_user_id_fkey'),
        ForeignKeyConstraint(['shift_id'], ['shifts.id'], ondelete='CASCADE', name='prediction_runs_shift_id_fkey'),
        ForeignKeyConstraint(['bus_model_id'], ['buses_models.id'], ondelete='RESTRICT', name='prediction_runs_bus_model_id_fkey'),
        ForeignKeyConstraint(['yearly_analysis_id'], ['yearly_analysis.id'], ondelete='SET NULL', name='prediction_runs_yearly_analysis_id_fkey'),
        PrimaryKeyConstraint('id', name='prediction_runs_pkey'),
        CheckConstraint(WORK_CONTEXT_CHECK, name='prediction_runs_agency_context_check'),
        Index('prediction_runs_agency_created_idx', 'agency_id_at_creation', text('created_at DESC'), text('id DESC')),
        Index('prediction_runs_audit_operation_idx', 'audit_operation_id'),
        Index('prediction_runs_shift_id_idx', 'shift_id'),
        Index('prediction_runs_bus_model_id_idx', 'bus_model_id'),
        Index('prediction_runs_yearly_analysis_id_idx', 'yearly_analysis_id'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    shift_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    bus_model_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    yearly_analysis_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    model_name: Mapped[str] = mapped_column(Text, nullable=False)
    prediction_stack: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'legacy'")
    )
    auxiliary_estimator_release: Mapped[Optional[str]] = mapped_column(Text)
    external_temp_celsius: Mapped[decimal.Decimal] = mapped_column(Numeric, nullable=False)
    auxiliary_heating_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'default'"))
    occupancy_percent: Mapped[decimal.Decimal] = mapped_column(Numeric, nullable=False, server_default=text("50"))
    contextual_parameters: Mapped[Optional[dict]] = mapped_column(JSONB)
    summary: Mapped[Optional[dict]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))
    completed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))

    agency_id_at_creation: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    agency_name_at_creation: Mapped[Optional[str]] = mapped_column(String(500))
    started_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    audit_operation_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)

    user: Mapped['Users'] = relationship('Users', back_populates='prediction_runs')
    shift: Mapped['Shifts'] = relationship('Shifts', back_populates='prediction_runs')
    bus_model: Mapped['BusesModels'] = relationship('BusesModels', back_populates='prediction_runs')
    yearly_analysis: Mapped[Optional['YearlyAnalysis']] = relationship('YearlyAnalysis')
    trip_predictions: Mapped[list['TripPredictions']] = relationship('TripPredictions', back_populates='prediction_run', cascade='all, delete-orphan')


class TripPredictions(Base):
    __tablename__ = 'trip_predictions'
    __table_args__ = (
        ForeignKeyConstraint(['prediction_run_id'], ['prediction_runs.id'], ondelete='CASCADE', name='trip_predictions_run_id_fkey'),
        ForeignKeyConstraint(['trip_id'], ['gtfs_trips.id'], ondelete='CASCADE', name='trip_predictions_trip_id_fkey'),
        PrimaryKeyConstraint('id', name='trip_predictions_pkey'),
        Index('trip_predictions_run_id_idx', 'prediction_run_id'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    prediction_run_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    trip_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    prediction_kwh: Mapped[decimal.Decimal] = mapped_column(Numeric, nullable=False)
    prediction_median_kwh: Mapped[Optional[decimal.Decimal]] = mapped_column(Numeric)
    drivetrain_kwh: Mapped[Optional[decimal.Decimal]] = mapped_column(Numeric)
    auxiliary_kwh: Mapped[Optional[decimal.Decimal]] = mapped_column(Numeric)
    mass_sensitivity_kwh_per_kwh_batt: Mapped[Optional[decimal.Decimal]] = mapped_column(Numeric)
    quantiles: Mapped[Optional[dict]] = mapped_column(JSONB)
    component_breakdown: Mapped[Optional[dict]] = mapped_column(JSONB)

    prediction_run: Mapped['PredictionRuns'] = relationship('PredictionRuns', back_populates='trip_predictions')
    trip: Mapped['GtfsTrips'] = relationship('GtfsTrips')


class OptimizationRuns(Base):
    __tablename__ = 'optimization_runs'
    __table_args__ = (
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL', name='optimization_runs_user_id_fkey'),
        ForeignKeyConstraint(['bus_model_id'], ['buses_models.id'], ondelete='RESTRICT', name='optimization_runs_bus_model_id_fkey'),
        PrimaryKeyConstraint('id', name='optimization_runs_pkey'),
        CheckConstraint(WORK_CONTEXT_CHECK, name='optimization_runs_agency_context_check'),
        Index('optimization_runs_agency_created_idx', 'agency_id_at_creation', text('created_at DESC'), text('id DESC')),
        Index('optimization_runs_audit_operation_idx', 'audit_operation_id'),
        Index('optimization_runs_user_id_idx', 'user_id'),
        Index('optimization_runs_bus_model_id_idx', 'bus_model_id'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    bus_model_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    input_params: Mapped[dict] = mapped_column(JSONB, nullable=False)
    prediction_run_ids: Mapped[Optional[list]] = mapped_column(JSONB)
    results: Mapped[Optional[dict]] = mapped_column(JSONB)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))
    completed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    agency_id_at_creation: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    agency_name_at_creation: Mapped[Optional[str]] = mapped_column(String(500))
    started_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    audit_operation_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)

    user: Mapped['Users'] = relationship('Users')
    bus_model: Mapped['BusesModels'] = relationship('BusesModels')


class Shifts(Base):
    __tablename__ = 'shifts'
    __table_args__ = (
        ForeignKeyConstraint(['bus_id'], ['buses.id'], ondelete='CASCADE', onupdate='CASCADE', name='shifts_bus_id_fkey'),
        PrimaryKeyConstraint('id', name='shifts_pkey'),
        Index('idx_shifts_bus_id', 'bus_id'),
        Index('shifts_name_idx', 'name')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    bus_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)

    service_weekday: Mapped[Optional[str]] = mapped_column(Text)
    programme: Mapped[Optional[dict]] = mapped_column(JSONB)

    bus: Mapped[Optional['Buses']] = relationship('Buses', back_populates='shifts')
    shifts_structures: Mapped[list['ShiftsStructures']] = relationship('ShiftsStructures', back_populates='shift')
    prediction_runs: Mapped[list['PredictionRuns']] = relationship('PredictionRuns', back_populates='shift', passive_deletes=True)


class ShiftsStructures(Base):
    __tablename__ = 'shifts_structures'
    __table_args__ = (
        ForeignKeyConstraint(['shift_id'], ['shifts.id'], ondelete='CASCADE', onupdate='CASCADE', name='shifts_structures_shift_fk'),
        ForeignKeyConstraint(['trip_id'], ['gtfs_trips.id'], ondelete='CASCADE', onupdate='CASCADE', name='shifts_structures_trip_fk'),
        PrimaryKeyConstraint('id', name='shifts_structures_pkey'),
        UniqueConstraint('trip_id', 'shift_id', 'sequence_number', name='shifts_structures_unique'),
        Index('shifts_structures_seq_idx', 'sequence_number'),
        Index('shifts_structures_shift_idx', 'shift_id'),
        Index('shifts_structures_trip_idx', 'trip_id')
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    trip_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    shift_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)

    shift: Mapped['Shifts'] = relationship('Shifts', back_populates='shifts_structures')
    trip: Mapped['GtfsTrips'] = relationship('GtfsTrips', back_populates='shifts_structures')


class YearlyAnalysis(Base):
    __tablename__ = 'yearly_analysis'
    __table_args__ = (
        ForeignKeyConstraint(['optimization_run_id'], ['optimization_runs.id'], ondelete='SET NULL', name='yearly_analysis_optimization_run_id_fkey'),
        ForeignKeyConstraint(['weather_temperature_series_id'], ['weather_temperature_series.id'], ondelete='SET NULL', name='yearly_analysis_weather_temperature_series_id_fkey'),
        CheckConstraint('weather_cluster_k IS NULL OR weather_cluster_k > 0', name='yearly_analysis_weather_cluster_k_check'),
        PrimaryKeyConstraint('id', name='yearly_analysis_pkey'),
        CheckConstraint(WORK_CONTEXT_CHECK, name='yearly_analysis_agency_context_check'),
        Index('yearly_analysis_agency_created_idx', 'agency_id_at_creation', text('created_at DESC'), text('id DESC')),
        Index('yearly_analysis_optimization_run_id_idx', 'optimization_run_id'),
        Index('yearly_analysis_weather_temperature_series_idx', 'weather_temperature_series_id'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    optimization_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    weather_temperature_series_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    weather_cluster_k: Mapped[Optional[int]] = mapped_column(Integer)
    weather_cluster_start_time: Mapped[Optional[str]] = mapped_column(String(5))
    weather_cluster_end_time: Mapped[Optional[str]] = mapped_column(String(5))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    features: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))

    agency_id_at_creation: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    agency_name_at_creation: Mapped[Optional[str]] = mapped_column(String(500))

    optimization_run: Mapped[Optional['OptimizationRuns']] = relationship('OptimizationRuns')


class YearlyAnalysisWeatherRevisions(Base):
    __tablename__ = 'yearly_analysis_weather_revisions'
    __table_args__ = (
        ForeignKeyConstraint(['yearly_analysis_id'], ['yearly_analysis.id'], ondelete='CASCADE', name='yearly_analysis_weather_revisions_analysis_fkey'),
        ForeignKeyConstraint(['previous_temperature_series_id'], ['weather_temperature_series.id'], ondelete='SET NULL', name='yearly_analysis_weather_revisions_previous_series_fkey'),
        ForeignKeyConstraint(['new_temperature_series_id'], ['weather_temperature_series.id'], ondelete='SET NULL', name='yearly_analysis_weather_revisions_new_series_fkey'),
        CheckConstraint("status IN ('pending', 'completed', 'failed', 'rolled_back')", name='yearly_analysis_weather_revisions_status_check'),
        PrimaryKeyConstraint('id', name='yearly_analysis_weather_revisions_pkey'),
        Index('yearly_analysis_weather_revisions_analysis_created_idx', 'yearly_analysis_id', 'created_at'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    yearly_analysis_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    previous_temperature_series_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    new_temperature_series_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid)
    previous_cluster_k: Mapped[Optional[int]] = mapped_column(Integer)
    previous_cluster_start_time: Mapped[Optional[str]] = mapped_column(String(5))
    previous_cluster_end_time: Mapped[Optional[str]] = mapped_column(String(5))
    previous_features: Mapped[dict] = mapped_column(JSONB, nullable=False)
    previous_prediction_run_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    new_prediction_run_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('now()'))
    completed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))
    rolled_back_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True))


class BusesManufacturers(Base):
    __tablename__ = 'buses_manufacturers'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='buses_manufacturers_pkey'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    name: Mapped[str] = mapped_column(Text, nullable=False)

    models_refs: Mapped[list['BusesModelsRefs']] = relationship('BusesModelsRefs', back_populates='manufacturer')


class BusesModelsRefs(Base):
    __tablename__ = 'buses_models_refs'
    __table_args__ = (
        ForeignKeyConstraint(['buses_manufacturer_id'], ['buses_manufacturers.id'], name='buses_models_refs_manufacturer_fk'),
        PrimaryKeyConstraint('id', name='buses_models_refs_pkey'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('gen_random_uuid()'))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    buses_manufacturer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)

    manufacturer: Mapped['BusesManufacturers'] = relationship('BusesManufacturers', back_populates='models_refs')


class BusesLcaData(Base):
    __tablename__ = 'buses_lca_data'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='buses_lca_data_pkey'),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    traffic_characteristics: Mapped[Optional[str]] = mapped_column(Text)
    functional_unit: Mapped[str] = mapped_column(VARCHAR, nullable=False)
    size: Mapped[Optional[str]] = mapped_column(VARCHAR)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    vehicle_subtype: Mapped[Optional[str]] = mapped_column(VARCHAR)
    powertrain: Mapped[Optional[str]] = mapped_column(VARCHAR)
    geography: Mapped[Optional[str]] = mapped_column(VARCHAR)
    passenger_capacity: Mapped[Optional[decimal.Decimal]] = mapped_column(Numeric)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)


# Email verification is optional storage until its public flow is implemented.
class EmailVerificationAccounts(Base):
    __tablename__ = 'email_verification_accounts'
    __table_args__ = (
        *[CheckConstraint(value, name=name) for name, value in EMAIL_VERIFICATION_ACCOUNTS_CHECKS.items()],
        PrimaryKeyConstraint('user_id', name='email_verification_accounts_pkey'),
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete="CASCADE", name='email_verification_accounts_fkey_0'),
        {"schema": "public"},
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    verified_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)
    recorded_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))


class EmailVerificationRequests(Base):
    __tablename__ = 'email_verification_requests'
    __table_args__ = (
        *[CheckConstraint(value, name=name) for name, value in EMAIL_VERIFICATION_REQUESTS_CHECKS.items()],
        PrimaryKeyConstraint('id', name='email_verification_requests_pkey'),
        ForeignKeyConstraint(['user_id'], ['users.id'], ondelete="CASCADE", name='email_verification_requests_fkey_0'),
        ForeignKeyConstraint(['inviter_id'], ['users.id'], ondelete="CASCADE", name='email_verification_requests_fkey_1'),
        ForeignKeyConstraint(['agency_id'], ['gtfs_agencies.id'], ondelete="CASCADE", name='email_verification_requests_fkey_2'),
        UniqueConstraint('id','purpose','created_at','expires_at', name='email_verification_requests_unique_0'),
        Index('email_verification_requests_email_idx', 'email_hash','id'),
        Index('email_verification_requests_expiry_idx', 'expires_at','id'),
        Index('email_verification_requests_retention_idx', text('LEAST(expires_at, consumed_at, invalidated_at)'), 'id'),
        {"schema": "public"},
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, primary_key=True, server_default=text('gen_random_uuid()'))
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    inviter_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    agency_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    requested_role: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    email_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    credential_binding: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    binding_key_version: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    payload_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    encryption_key_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    consumed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)
    invalidated_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)


class EmailVerificationJobs(Base):
    __tablename__ = 'email_verification_jobs'
    __table_args__ = (
        *[CheckConstraint(value, name=name) for name, value in EMAIL_VERIFICATION_JOBS_CHECKS.items()],
        PrimaryKeyConstraint('id', name='email_verification_jobs_pkey'),
        ForeignKeyConstraint(['request_id', 'purpose', 'request_created_at', 'expires_at'], ['public.email_verification_requests.id', 'public.email_verification_requests.purpose', 'public.email_verification_requests.created_at', 'public.email_verification_requests.expires_at'], ondelete="CASCADE", name='email_verification_jobs_fkey_0'),
        UniqueConstraint('id','request_id','purpose','created_at','expires_at','delivery_kind', name='email_verification_jobs_unique_0'),
        Index('email_verification_jobs_ready_idx', 'state','next_attempt_at','id'),
        Index('email_verification_jobs_expiry_idx', 'expires_at','id'),
        Index('email_verification_jobs_retention_idx', text('LEAST(expires_at, completed_at)'), 'id'),
        Index('email_verification_jobs_lease_idx', 'lease_expires_at','id'),
        Index('email_verification_jobs_request_idx', 'request_id','id'),
        {"schema": "public"},
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, primary_key=True, server_default=text('gen_random_uuid()'))
    request_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'verification_link'::text"))
    request_created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'::text"))
    payload_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    payload_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    encryption_key_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('0'))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    next_attempt_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False, server_default=text('clock_timestamp()'))
    prepared_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)
    lease_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    lease_started_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)
    lease_expires_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)
    completed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)


class EmailVerificationTokens(Base):
    __tablename__ = 'email_verification_tokens'
    __table_args__ = (
        *[CheckConstraint(value, name=name) for name, value in EMAIL_VERIFICATION_TOKENS_CHECKS.items()],
        PrimaryKeyConstraint('id', name='email_verification_tokens_pkey'),
        ForeignKeyConstraint(['job_id', 'request_id', 'purpose', 'created_at', 'expires_at', 'delivery_kind'], ['public.email_verification_jobs.id', 'public.email_verification_jobs.request_id', 'public.email_verification_jobs.purpose', 'public.email_verification_jobs.created_at', 'public.email_verification_jobs.expires_at', 'public.email_verification_jobs.delivery_kind'], ondelete="CASCADE", name='email_verification_tokens_fkey_0'),
        UniqueConstraint('token_hash', name='email_verification_tokens_unique_0'),
        UniqueConstraint('job_id', name='email_verification_tokens_unique_1'),
        Index('email_verification_tokens_request_idx', 'request_id','id'),
        Index('email_verification_tokens_expiry_idx', 'expires_at','id'),
        Index('email_verification_tokens_retention_idx', text('LEAST(expires_at, consumed_at, invalidated_at)'), 'id'),
        {"schema": "public"},
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, primary_key=True, server_default=text('gen_random_uuid()'))
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'verification_link'::text"))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    credential_binding: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    binding_key_version: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(True), nullable=False)
    consumed_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)
    invalidated_at: Mapped[Optional[datetime.datetime]] = mapped_column(DateTime(True), nullable=True)
