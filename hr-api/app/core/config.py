from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=False)

    APP_NAME: str = "UniOps HR API"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "development"

    API_V1_PREFIX: str = "/api/v1"

    # The plant's time zone: "today" for due dates, reminders and grant end dates.
    COMPANY_TIMEZONE: str = "America/Toronto"
    ALLOWED_ORIGINS: list[str] = [
        "http://localhost:5174",  # Portal
        "http://localhost:5183",  # HR frontend
    ]

    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "epms"
    POSTGRES_PASSWORD: str = "epms_dev"
    POSTGRES_DB: str = "epms"

    @property
    def DATABASE_URL(self) -> str:
        return (f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
                f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}")

    @property
    def DATABASE_URL_SYNC(self) -> str:
        return (f"postgresql+psycopg2://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
                f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}")

    JWT_SECRET_KEY: str  # required, shared with the other services
    JWT_ALGORITHM: str = "HS256"

    # Where a Task Inbox card and an e-mail link send people.
    HR_URL: str = "http://localhost:5183"

    # Signed paper scans (PR-PAP-03) are stored here, not in file-api, whose
    # download needs only a sign-in (PR-PRV-09: same access as the review).
    MAX_UPLOAD_BYTES: int = 15 * 1024 * 1024
    UPLOAD_TYPES: list[str] = ["application/pdf", "image/png", "image/jpeg", "image/heic", "image/webp"]

    # The background sweep: closes tasks whose reason went away and withdraws
    # the open rounds of employees who left (PR-ORG-05). Off in tests.
    HR_SWEEP_ENABLED: bool = True
    HR_SWEEP_SECONDS: int = 300


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
