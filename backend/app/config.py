from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from environment variables (or a local .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Container Path Tracking"
    database_url: str = "postgresql+psycopg://tracking:tracking@localhost:5432/tracking"
    # IANA time zone of the port. Used to decide what "today" means on the
    # department dashboards.
    port_timezone: str = "Africa/Cairo"
    # Free storage days after discharge into the terminal yard, before storage
    # charges start. The study cites a grace period of about 3 days on
    # average; check the terminal's current tariff before relying on it.
    # Set to 0 to turn the free-storage alert off.
    free_storage_days: int = Field(default=3, ge=0)
    # Raise the free-storage alert this many days before the period ends.
    storage_warning_days: int = Field(default=1, ge=0)
    # How often the alert job runs when started with --loop.
    alert_check_interval_seconds: int = Field(default=300, ge=10)
    # How long a login token stays valid. One working shift by default.
    access_token_hours: int = Field(default=12, ge=1, le=24 * 30)


@lru_cache
def get_settings() -> Settings:
    return Settings()
