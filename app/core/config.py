"""
Configuration settings for Elettra Backend with external configuration file support
(Nested YAML structure + Pydantic v2 alias paths)
"""

import os
import json
import yaml
from pathlib import Path
from typing import List, Optional, Dict, Any, Callable

from pydantic_settings import BaseSettings
from pydantic import Field, ValidationError, model_validator, ConfigDict, AliasPath

from app.core.turnstile_config import TurnstileSettings
from app.core.auth_counter_config import AuthCounterSettings
from app.core.security_audit_config import SecurityAuditSettings
from app.core.supervision_config import SupervisionSettings
from app.core.public_agency_config import PublicAgencySettings
from app.core.password_recovery_config import PasswordRecoverySettings, RECOVERY_ENV_PATHS, consume_recovery_environment
from app.core.email_verification_config import (EmailVerificationSettings, VERIFICATION_ENV_PATHS, consume_verification_environment, validate_verification_secrets)

import logging

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Settings – values come from a **nested** YAML file via AliasPath mappings
# --------------------------------------------------------------------------- #
class Settings(BaseSettings):
    """
    Settings mapped from a nested YAML via AliasPath.
    No in-code defaults for required fields—your YAML should provide them.
    """

    # Pydantic v2 config
    model_config = ConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="allow",  # allow future keys without code changes
        hide_input_in_errors=True,
    )

    # ---- app ----
    app_name: str = Field(..., validation_alias=AliasPath("app", "name"))
    app_version: str = Field(..., validation_alias=AliasPath("app", "version"))
    debug: bool = Field(..., validation_alias=AliasPath("app", "debug"))

    personal_workspaces_enabled: bool = False

    # ---- database ----
    database_url: str = Field(..., validation_alias=AliasPath("database", "url"))
    database_echo: bool = Field(..., validation_alias=AliasPath("database", "echo"))

    # ---- server ----
    host: str = Field(..., validation_alias=AliasPath("server", "host"))
    port: int = Field(..., validation_alias=AliasPath("server", "port"))
    reload: bool = Field(..., validation_alias=AliasPath("server", "reload"))

    # ---- auth / JWT ----
    secret_key: str = Field(..., validation_alias=AliasPath("auth", "secret_key"))
    algorithm: str = Field(..., validation_alias=AliasPath("auth", "algorithm"))
    access_token_expire_minutes: int = Field(
        ..., gt=0, validation_alias=AliasPath("auth", "access_token_expire_minutes")
    )

    # Optional until the public auth routes are connected in the next steps.
    # A verifier without configuration always refuses verification.
    turnstile: Optional[TurnstileSettings] = None
    auth_counters: AuthCounterSettings = Field(default_factory=AuthCounterSettings)
    security_audit: Optional[SecurityAuditSettings] = None
    supervision: SupervisionSettings = Field(default_factory=SupervisionSettings)
    public_agencies: PublicAgencySettings = Field(default_factory=PublicAgencySettings)
    password_recovery: PasswordRecoverySettings = Field(default_factory=PasswordRecoverySettings)

    email_verification: EmailVerificationSettings = Field(default_factory=EmailVerificationSettings)

    @model_validator(mode="after")
    def _separate_verification_secrets(self):
        validate_verification_secrets(self)
        return self

    # ---- CORS ----
    allowed_origins: List[str] = Field(
        ..., validation_alias=AliasPath("cors", "origins")
    )
    # (If you later want to use cors.credentials/methods/headers, add fields + aliases.)

    # ---- logging ----
    log_level: str = Field(..., validation_alias=AliasPath("logging", "level"))
    log_format: str = Field(
        ..., validation_alias=AliasPath("logging", "format")
    )

    # ---- PVGIS ----
    pvgis_coerce_year: int = Field(..., validation_alias=AliasPath("pvgis", "coerce_year"))

    # ---- Elettra specifics ----
    max_route_length_km: float = Field(..., validation_alias=AliasPath("elettra", "max_route_length_km"))
    max_bus_capacity: int = Field(..., validation_alias=AliasPath("elettra", "max_bus_capacity"))
    battery_efficiency_factor: float = Field(..., validation_alias=AliasPath("elettra", "battery_efficiency_factor"))
    default_charging_power_kw: float = Field(..., validation_alias=AliasPath("elettra", "default_charging_power_kw"))

    # ---- Simulation ----
    optimization_mip_rel_gap: float = Field(
        default=1e-6, ge=0, le=1, allow_inf_nan=False,
        validation_alias="ELETTRA_OPTIMIZATION_MIP_REL_GAP",
    )
    max_concurrent_simulations: int = Field(
        ..., gt=0, validation_alias=AliasPath("simulation", "max_concurrent_simulations")
    )
    simulation_timeout_minutes: int = Field(
        ..., gt=0, validation_alias=AliasPath("simulation", "simulation_timeout_minutes")
    )

    # ---- File system ----
    temp_dir: str = Field(..., validation_alias=AliasPath("paths", "temp_dir"))
    upload_dir: str = Field(..., validation_alias=AliasPath("paths", "upload_dir"))
    elevation_profiles_path: str = Field(..., validation_alias=AliasPath("paths", "elevation_profiles_path"))

    # ---- Performance ----
    request_timeout_seconds: int = Field(
        ..., gt=0, validation_alias=AliasPath("performance", "request_timeout_seconds")
    )
    max_request_size_mb: int = Field(
        ..., gt=0, validation_alias=AliasPath("performance", "max_request_size_mb")
    )

    # ---- LCA (Life Cycle Analysis) API ----
    lca_api_base_url: str = Field(
        default="https://d2ztsj2ne13pqv.cloudfront.net",
        validation_alias=AliasPath("lca", "api_base_url"),
    )

    # Optional key (keep empty dict if missing)
    external_api_endpoints: Dict[str, str] = Field(default_factory=dict)

    # ------------------------------------------------------------------ #
    # Normalisers (Pydantic v2 style)
    # ------------------------------------------------------------------ #
    @model_validator(mode="before")
    @classmethod
    def _normalise_origins(cls, values: Dict[str, Any]):  # type: ignore[override]
        """
        Accept both:
          - top-level "allowed_origins": "a,b,c"
          - nested "cors": { "origins": "a,b,c" }
        and normalize to list[str].
        """
        values = consume_verification_environment(consume_recovery_environment(values))
        # Consume dotenv's flat audit keys rather than retaining a plaintext
        # secret in model_extra (Settings otherwise accepts unknown fields).
        overrides = {}
        audit_fields = {f'audit_{name}': name for name in
                        ('hash_key', 'hash_key_version', 'replica_id', 'storage_timeout_seconds')}
        for key in list(values):
            field = audit_fields.get(key.casefold())
            if field:
                raw = values.pop(key)
                overrides[field] = os.environ.get(key.upper(), raw)
        if overrides:
            existing = values.get('security_audit') or {}
            if isinstance(existing, SecurityAuditSettings):
                existing = {**existing.model_dump(), 'hash_key': existing.hash_key}
            values['security_audit'] = {**existing, **overrides}

        # Case 1: top-level flat value (rare, but allow it)
        raw_flat = values.get("allowed_origins")
        if isinstance(raw_flat, str):
            values["allowed_origins"] = [o.strip() for o in raw_flat.split(",") if o.strip()]

        # Case 2: nested under cors.origins
        cors = values.get("cors")
        if isinstance(cors, dict):
            raw_nested = cors.get("origins")
            if isinstance(raw_nested, str):
                cors["origins"] = [o.strip() for o in raw_nested.split(",") if o.strip()]
                values["cors"] = cors

        return values

    def get_database_url(self) -> str:  # Convenience wrapper
        return self.database_url


# --------------------------------------------------------------------------- #
# Loader helpers
# --------------------------------------------------------------------------- #

def load_config_from_file(config_path: str, *, strict: bool = False) -> Dict[str, Any]:
    """Load configuration from external file (JSON or YAML)"""
    if not os.path.exists(config_path):
        if strict:
            raise ValueError('Configuration file is unavailable.')
        logger.warning(f"Configuration file not found: {config_path}")
        return {}

    try:
        with open(config_path, "r", encoding="utf-8") as file:
            file_extension = Path(config_path).suffix.lower()

            if file_extension in [".yml", ".yaml"]:
                config_data = yaml.safe_load(file)
                if not strict:
                    config_data = config_data or {}
                logger.info("Loaded YAML configuration from: %s", config_path)
            elif file_extension == ".json":
                config_data = json.load(file)
                if not strict:
                    config_data = config_data or {}
                logger.info("Loaded JSON configuration from: %s", config_path)
            else:
                if strict:
                    raise ValueError('Configuration must be JSON or YAML.')
                logger.error("Unsupported configuration file format: %s", file_extension)
                return {}
        if strict and not isinstance(config_data, dict):
            raise ValueError('Configuration must be an object.')
        return config_data
    except Exception as e:  # pragma: no cover
        if strict:
            raise ValueError('Configuration file is invalid or unreadable.') from None
        logger.error("Error reading configuration file: %s", e)
        return {}


def _set_in_nested(d: Dict[str, Any], path: List[str], value: Any) -> None:
    """Set a nested key path in a dict, creating intermediate dicts."""
    cur = d
    for key in path[:-1]:
        if key not in cur or not isinstance(cur[key], dict):
            cur[key] = {}
        cur = cur[key]
    cur[path[-1]] = value


def get_settings(*, strict_file: bool = False) -> Settings:
    """
    Locate the configuration file, load it and return a validated Settings
    object. Missing keys raise a ValidationError and stop application startup.
    """
    cfg_path = os.getenv("ELETTRA_CONFIG_FILE")
    if not cfg_path:
        for candidate in (
            "config/elettra-config.yaml",
            "config/elettra-config.yml",
            "config/elettra-config.json",
            "config/elettra-config.docker.yaml",  # docker image default
            "./elettra-config.yaml",
            "./elettra-config.yml",
            "./elettra-config.json",
            "./elettra-config.docker.yaml",
        ):
            if Path(candidate).exists():
                cfg_path = candidate
                logger.info("Using configuration file: %s", cfg_path)
                break

    if not cfg_path:
        raise FileNotFoundError(
            "Configuration file not found. "
            "Set ELETTRA_CONFIG_FILE or place it at 'config/elettra-config.yaml'."
        )

    cfg_dict = load_config_from_file(cfg_path, strict=True) if strict_file else load_config_from_file(cfg_path)

    # Explicit environment variable overrides to nested paths
    # (kept minimal for container flexibility)
    def _as_bool(s: str) -> bool:
        return s.strip().lower() in ("1", "true", "yes", "on")

    def _as_csv_list(s: str) -> List[str]:
        return [o.strip() for o in s.split(",") if o.strip()]

    override_env_map: Dict[str, tuple[List[str], Callable[[str], Any]]] = {
        "DATABASE_URL": (["database", "url"], str),
        "APP_LOG_LEVEL": (["logging", "level"], str),
        "APP_DEBUG": (["app", "debug"], _as_bool),
        "APP_ALLOWED_ORIGINS": (["cors", "origins"], _as_csv_list),
        "APP_SECRET_KEY": (["auth", "secret_key"], str),
        "LCA_API_BASE_URL": (["lca", "api_base_url"], str),
    }

    for env_key, (path_keys, caster) in override_env_map.items():
        raw = os.environ.get(env_key)
        if raw is not None and raw.strip():
            try:
                val = caster(raw)
                _set_in_nested(cfg_dict, path_keys, val)
                logger.info("Overrode config '%s' from ENV '%s'", ".".join(path_keys), env_key)
            except Exception as exc:
                logger.error("Failed to apply ENV override %s: %s", env_key, exc)

    # Preserve even empty values so invalid overrides cannot silently fall back
    # to a different secret/mode from the configuration file. Let Pydantic
    # validate numeric values; no raw credential values are written to logs.
    for env_key, field_name in {
        "TURNSTILE_MODE": "mode",
        "TURNSTILE_SECRET_KEY": "secret_key",
        "TURNSTILE_ALLOWED_HOSTNAMES": "allowed_hostnames",
        "TURNSTILE_TIMEOUT_SECONDS": "timeout_seconds",
    }.items():
        raw = os.environ.get(env_key)
        if raw is not None:
            value = _as_csv_list(raw) if field_name == "allowed_hostnames" else raw
            _set_in_nested(cfg_dict, ["turnstile", field_name], value)

    for env_key,path in RECOVERY_ENV_PATHS.items():
        if env_key in os.environ:
            raw=os.environ[env_key]
            if path[-1] in {'encryption_keys','binding_keys'}:
                try:raw=json.loads(raw) if raw.strip() else {}
                except ValueError:raise ValueError('Recovery keyrings must be JSON objects') from None
            _set_in_nested(cfg_dict,['password_recovery',*path],raw)

    for env_key, path in VERIFICATION_ENV_PATHS.items():
        if env_key in os.environ:
            raw = os.environ[env_key]
            if path[-1] in {'encryption_keys', 'binding_keys'}:
                try:
                    raw = json.loads(raw) if raw.strip() else {}
                except ValueError:
                    raise ValueError('Verification keyrings must be JSON objects') from None
            _set_in_nested(cfg_dict, ['email_verification', *path], raw)

    for field_name in ('hash_key', 'hash_key_version', 'replica_id', 'storage_timeout_seconds'):
        env_key = f'AUDIT_{field_name.upper()}'
        if env_key in os.environ:
            _set_in_nested(cfg_dict, ['security_audit', field_name], os.environ[env_key])

    for kind in ("login", "register", "email_check"):
        for field_name in ("window_seconds", "ip_limit", "account_limit", "pair_limit"):
            env_key = f"AUTH_{kind.upper()}_{field_name.upper()}"
            if env_key in os.environ:
                policy_name = "registration" if kind == "register" else kind
                _set_in_nested(cfg_dict, ["auth_counters", policy_name, field_name], os.environ[env_key])
    for field_name in ("failure_window_seconds", "login_failure_threshold", "cleanup_batch_size", "storage_timeout_seconds"):
        env_key = f"AUTH_COUNTER_{field_name.upper()}"
        if env_key in os.environ:
            _set_in_nested(cfg_dict, ["auth_counters", field_name], os.environ[env_key])

    try:
        return Settings(**cfg_dict)
    except ValidationError as err:  # pragma: no cover
        logger.error("Invalid / incomplete configuration file '%s':\n%s", cfg_path, err)
        raise


# Global settings instance (simple cache)
_settings: Optional[Settings] = None

def get_cached_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = get_settings()
    return _settings


def validate_runtime_secrets(
    runtime_settings: Settings,
    *,
    testing: bool | None = None,
) -> None:
    """Reject placeholder or weak signing secrets outside debug/test runs."""

    if testing is None:
        testing = os.getenv("ELETTRA_TESTING") == "1"
    if testing or runtime_settings.debug:
        return

    secret = runtime_settings.secret_key.strip()
    if (
        len(secret) < 32
        or secret.upper().startswith("CHANGE_ME")
        or secret.casefold() in {"secret", "changeme", "change-me"}
    ):
        raise RuntimeError(
            "APP_SECRET_KEY must be overridden with a non-placeholder secret "
            "of at least 32 characters"
        )

def reload_settings():
    global _settings
    _settings = None
    _settings = get_settings()
    logger.info("Settings reloaded")


# --------------------------------------------------------------------------- #
# Helper used later to merge defaults back into the YAML file
# --------------------------------------------------------------------------- #

def _write_yaml(path: Path, data: Dict[str, Any]) -> None:  # pragma: no cover
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, sort_keys=False)
        logger.info("📄 Added missing keys – configuration file updated at %s", path)
    except Exception as exc:
        logger.error("Unable to write updated configuration file %s: %s", path, exc)

def _merge_defaults(original: Dict[str, Any], defaults: Dict[str, Any]) -> bool:
    updated = False
    for key, value in defaults.items():
        if key not in original:
            original[key] = value
            updated = True
    return updated
