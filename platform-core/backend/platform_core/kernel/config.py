"""PlatformConfig (CORE_DESIGN §4.0): all infrastructure configuration in one object, built once."""

from __future__ import annotations

from datetime import timedelta
from ipaddress import IPv4Network, IPv6Network
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .errors import BusinessError, ConfigError
from .secrets import SecretRef
from .time import validate_zone

MASK = "***"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)


class HttpConfig(_Frozen):
    max_json_bytes: int = 1 << 20
    max_upload_bytes: int = 50 << 20
    request_timeout: timedelta = timedelta(seconds=30)
    statement_timeout: timedelta = timedelta(seconds=15)
    idle_in_transaction_timeout: timedelta = timedelta(seconds=30)
    lock_timeout: timedelta = timedelta(seconds=5)
    metrics_bind: str | None = None


class AuditingConfig(_Frozen):
    partitions_ahead: int = Field(default=3, ge=1, le=36)


class MailConfig(_Frozen):
    host: str
    port: int = 587
    username: str | None = None
    password: SecretStr | SecretRef | None = None


def _coerce_secret_ref(value: Any) -> Any:
    return SecretRef(value) if isinstance(value, str) else value


class PlatformConfig(_Frozen):
    app_name: str
    environment: Literal["dev", "test", "prod"]  # required, no default (config.environment_missing)
    business_zone: str  # required, no default; validated with ZoneInfo
    base_url: str = "http://localhost"
    allowed_origins: tuple[str, ...] = ()
    database: SecretRef = SecretRef("PLATFORM_DATABASE_URL")
    identity: dict[str, Any] | None = None
    trusted_proxies: tuple[IPv4Network | IPv6Network, ...] = ()
    http: HttpConfig = HttpConfig()
    default_locale: str = "en"
    list_max_page: int = 200
    auditing: AuditingConfig = AuditingConfig()
    storage: dict[str, Any] | None = None
    mail: MailConfig | None = None
    jobs: dict[str, Any] | None = None
    feature_ceiling: frozenset[str] = frozenset()

    @field_validator("database", mode="before")
    @classmethod
    def _database(cls, value: Any) -> Any:
        return _coerce_secret_ref(value)

    @field_validator("business_zone")
    @classmethod
    def _zone(cls, value: str) -> str:
        try:
            validate_zone(value)
        except BusinessError as exc:
            raise ValueError(exc.code) from None  # pydantic wraps it; build() maps it to config.*
        return value

    @classmethod
    def build(cls, **values: Any) -> "PlatformConfig":
        """Validate, mapping missing or invalid required settings to stable config.* codes."""
        try:
            return cls(**values)
        except ValidationError as exc:
            raise _config_error(exc) from None

    def report(self) -> dict[str, Any]:
        """The install report view: every secret shown as ***."""
        return _masked(self)

    def __repr__(self) -> str:
        return f"PlatformConfig({self.report()!r})"

    __str__ = __repr__


def _masked(value: Any) -> Any:
    if isinstance(value, (SecretStr, SecretRef)):
        return MASK if isinstance(value, SecretStr) else f"SecretRef({value.name})"
    if isinstance(value, BaseModel):
        return {name: _masked(getattr(value, name)) for name in type(value).model_fields}
    if isinstance(value, (tuple, list, frozenset, set)):
        return [_masked(v) for v in value]
    if isinstance(value, dict):
        return {k: (MASK if any(s in str(k).lower() for s in ("secret", "password", "token", "key")) else _masked(v))
                for k, v in value.items()}
    return value if isinstance(value, (str, int, float, bool, type(None))) else str(value)


def _config_error(exc: ValidationError) -> ConfigError:
    for err in exc.errors():
        loc = err.get("loc", ())
        name = str(loc[0]) if loc else ""
        if name == "environment":
            return ConfigError("config.environment_missing" if err["type"] == "missing" else "config.environment_invalid")
        if name == "business_zone":
            return ConfigError("config.business_zone_missing" if err["type"] == "missing" else "config.business_zone_invalid")
    first = exc.errors()[0]
    return ConfigError("config.invalid", {"field": ".".join(str(p) for p in first.get("loc", ()))})


class _EnvSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PLATFORM_", env_nested_delimiter="__", extra="ignore")
    app_name: str = "platform"
    environment: str | None = None
    business_zone: str | None = None
    base_url: str | None = None
    database: str | None = None


def load_config(**overrides: Any) -> PlatformConfig:
    """Built once from pydantic-settings (env prefix PLATFORM_), then validated as PlatformConfig."""
    env = {k: v for k, v in _EnvSettings().model_dump().items() if v is not None}
    env.update(overrides)
    return PlatformConfig.build(**env)
