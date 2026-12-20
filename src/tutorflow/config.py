"""Валидируемая конфигурация процесса из переменных окружения."""

from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretBytes, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from tutorflow.modules.identity.delivery import DeliverySettings
from tutorflow.modules.identity.domain import IdentityPolicy
from tutorflow.modules.identity.security import MINIMUM_SECRET_BYTES, PasswordHashingSettings


DEFAULT_METRICS_DIRECTORY = Path.cwd() / ".artifacts" / "metrics"


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="IDENTITY_",
        frozen=True,
        hide_input_in_errors=True,
        env_nested_delimiter="__",
        nested_model_default_partial_update=True,
    )
    database_url: Annotated[SecretStr, Field(min_length=1)]


class HttpSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TUTORFLOW_HTTP_", frozen=True)
    self_booking_enabled: bool = False
    max_request_body_bytes: Annotated[int, Field(gt=0)] = 64 * 1024
    max_paper_json_bytes: Annotated[int, Field(gt=0, le=32 * 1024 * 1024)] = 20 * 1024 * 1024
    max_assignment_json_bytes: Annotated[int, Field(gt=0, le=16 * 1024 * 1024)] = 2 * 1024 * 1024


class MonitoringSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TUTORFLOW_METRICS_", frozen=True, hide_input_in_errors=True
    )
    token: SecretStr = SecretStr("")
    directory: Path = DEFAULT_METRICS_DIRECTORY


class NotificationSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TUTORFLOW_NOTIFICATIONS_", frozen=True)
    reminder_hours: Annotated[int, Field(ge=1, le=168)] = 24


class Settings(DatabaseSettings):
    identity_secret: Annotated[
        SecretBytes, Field(min_length=MINIMUM_SECRET_BYTES, validation_alias="IDENTITY_SECRET")
    ]
    secure_cookie: bool = True
    delivery: DeliverySettings = Field(default_factory=DeliverySettings)
    policy: IdentityPolicy = IdentityPolicy()
    password_hashing: PasswordHashingSettings = Field(default_factory=PasswordHashingSettings)


def database_url() -> str:
    return DatabaseSettings.model_validate({}).database_url.get_secret_value()
