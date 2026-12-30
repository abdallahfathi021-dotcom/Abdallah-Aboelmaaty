from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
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
    # Mail server for delay alerts. Without a host, alerts are not emailed.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    # "starttls" (port 587), "tls" (port 465), or "none" for a local relay.
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    # Address the alerts are sent from. Required with a host.
    smtp_from: str | None = None
    # How long a login token stays valid. One working shift by default.
    access_token_hours: int = Field(default=12, ge=1, le=24 * 30)
    # After this many failed logins within login_lock_minutes, the username has
    # to wait until they are that old.
    login_max_failures: int = Field(default=5, ge=1)
    # The same per client address, over all usernames. Higher, because a whole
    # office can share one address. Set to 0 to turn it off.
    login_max_failures_per_address: int = Field(default=50, ge=0)
    login_lock_minutes: int = Field(default=10, ge=1, le=24 * 60)

    @model_validator(mode="after")
    def _smtp_is_complete(self) -> Self:
        if not self.smtp_host:
            return self
        if not self.smtp_from:
            raise ValueError("SMTP_FROM is required when SMTP_HOST is set")
        if bool(self.smtp_username) != bool(self.smtp_password):
            raise ValueError("set both SMTP_USERNAME and SMTP_PASSWORD, or neither")
        if self.smtp_username and self.smtp_security == "none":
            raise ValueError("SMTP_SECURITY=none would send the SMTP password unencrypted")
        return self

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host)


@lru_cache
def get_settings() -> Settings:
    return Settings()
