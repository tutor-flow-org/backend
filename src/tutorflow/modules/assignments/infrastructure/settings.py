"""Конфигурация ограничений загрузки материалов."""

from pydantic_settings import BaseSettings, SettingsConfigDict

from tutorflow.modules.assignments.domain.policies import AssignmentPolicy


class AssignmentSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TUTORFLOW_ASSIGNMENTS_",
        extra="ignore",
        env_nested_delimiter="__",
        nested_model_default_partial_update=True,
        frozen=True,
    )
    policy: AssignmentPolicy = AssignmentPolicy()
