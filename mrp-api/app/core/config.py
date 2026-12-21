from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # ── App ──────────────────────────────────────────────────────────────────
    APP_NAME: str = "UniOps MRP API"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "development"

    # ── API ──────────────────────────────────────────────────────────────────
    API_V1_PREFIX: str = "/api/v1"
    ALLOWED_ORIGINS: list[str] = [
        "http://localhost:5173",  # EPMS frontend
        "http://localhost:5174",  # UniOps Portal
        "http://localhost:5175",  # OA frontend
        "http://localhost:5176",  # VMS frontend
        "http://localhost:5177",  # Finance frontend
        "http://localhost:5178",  # Booking frontend
        "http://localhost:3000",
        "http://localhost:5182",  # Sales frontend
    ]

    # ── Database ─────────────────────────────────────────────────────────────
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "epms"
    POSTGRES_PASSWORD: str = "epms_dev"
    POSTGRES_DB: str = "epms"

    @property
    def DATABASE_URL(self) -> str:
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def DATABASE_URL_SYNC(self) -> str:
        """Sync URL used by Alembic migrations."""
        return (
            f"postgresql+psycopg2://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    # ── JWT (shared with other services) ──────────────────────────────────────
    JWT_SECRET_KEY: str  # required — no default (fail-closed; set via env/.env)
    JWT_ALGORITHM: str = "HS256"

    # ── Cross-service URLs ────────────────────────────────────────────────────
    APPROVAL_API_URL: str = "http://localhost:8003/approval/v1"
    EPMS_API_URL: str = "http://localhost:8000"
    MDM_API_URL: str = "http://localhost:8002"
    MDM_API_TIMEOUT_SECONDS: float = 30.0
    IDENTITY_API_URL: str = "http://localhost:8009"
    IDENTITY_API_TIMEOUT_SECONDS: float = 10.0

    # ── AI Assistant ─────────────────────────────────────────────────────────
    # Whether this service answers POST /assistant-data/answer/{name} at all.
    ASSISTANT_ANSWERS_ENABLED: bool = False

    # ── WMS (Flux) Oracle read-only connection ──────────────────────────────────
    # The Flux WMS Oracle server is <=11g — python-oracledb's thin mode refuses
    # to connect to it (DPY-3010), so mrp-api's WMS sync must use thick mode via
    # an Instant Client (see Dockerfile / oracle_client_lib below).
    wms_host: str | None = None
    wms_port: int = 1521
    wms_service: str | None = None
    wms_user: str | None = None
    wms_password: str | None = None

    # Connect timeout (TCP handshake, oracledb.connect()'s own
    # tcp_connect_timeout kwarg) and per-round-trip query timeout
    # (Connection.call_timeout, milliseconds, thick-mode-only) for the
    # single-lot lookup in app/services/wms_lot_lookup.py. Deliberately
    # short and separate from any bulk-sync timeout: a design-doc-mandated
    # "never block the save" read on the request path must fail fast, not
    # hang a request (or, pre-I6-fix, the whole event loop) waiting on a
    # blackholed WMS host (I6, final-phase review).
    wms_lookup_connect_timeout_seconds: float = 5.0
    wms_lookup_query_timeout_ms: int = 5000

    oracle_client_lib: str = "/opt/oracle/instantclient_19_28"

    # ── WMS sync scheduler ──────────────────────────────────────────────────
    # HOW OFTEN the mirror refreshes is not here — it is the
    # `wms_sync_interval_minutes` planning parameter, so an admin can change
    # it without a redeploy (see app/services/wms_sync/scheduler.py). These two
    # are deployment concerns: whether this process runs the loop at all
    # (tests and one-off containers set it false), and how often it wakes up to
    # ask whether a sync is due.
    WMS_SYNC_SCHEDULER_ENABLED: bool = True
    WMS_SYNC_TICK_SECONDS: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
