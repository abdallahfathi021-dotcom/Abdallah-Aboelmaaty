from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from environment variables (or a local .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Container Path Tracking"
    database_url: str = "postgresql+psycopg://tracking:tracking@localhost:5432/tracking"
    # IANA time zone of the port. Used to decide what "today" means on the
    # department dashboards.
    port_timezone: str = "Africa/Cairo"


@lru_cache
def get_settings() -> Settings:
    return Settings()
