from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8",
                                      case_sensitive=False, extra="ignore")

    APP_NAME: str = "UniOps Assistant API"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "development"
    API_V1_PREFIX: str = "/api/v1"
    ALLOWED_ORIGINS: list[str] = [f"http://localhost:{p}" for p in (*range(5173, 5182), 3000)]

    # The shared database: the assistant's own two tables (usage, marked questions) and
    # the plant's time zone. Everything else comes from the services below.
    DATABASE_URL: str

    JWT_SECRET_KEY: str  # required — no default (fail-closed; set via env/.env)
    JWT_ALGORITHM: str = "HS256"

    # Without it every question that needs the model is answered 503.
    anthropic_api_key: str = ""

    EPMS_API_URL: str = "http://localhost:8000"
    BUDGET_API_URL: str = "http://localhost:8007"
    FINANCE_API_URL: str = "http://localhost:8004"
    MRP_API_URL: str = "http://localhost:8011"
    MDM_API_URL: str = "http://localhost:8002"
    EXPENSE_API_URL: str = "http://localhost:8006"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
