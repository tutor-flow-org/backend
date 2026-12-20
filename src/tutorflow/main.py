"""Фабрика приложения FastAPI и общие HTTP-обработчики."""

from asyncio import Lock, to_thread
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
from typing import Any, Literal

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from tutorflow.api_v1 import PREFIX, router
from tutorflow.bootstrap import Services
from tutorflow.config import HttpSettings
from tutorflow.dependencies import resolve_services
from tutorflow.http.problems import (
    PROBLEM_RESPONSES,
    http_problem,
    register_problem_schemas,
    validation_problem,
)
from tutorflow.http.request import RequestBodyLimit
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.infrastructure.settings import AssignmentSettings
from tutorflow.modules.assignments.presentation.http.problems import assignment_problem
from tutorflow.modules.groups.domain import GroupError
from tutorflow.modules.groups.router import group_problem
from tutorflow.modules.identity.domain import IdentityError
from tutorflow.modules.identity.router import identity_problem
from tutorflow.modules.scheduling.domain.exceptions import LessonError
from tutorflow.modules.scheduling.presentation.http.lesson_problems import lesson_problem
from tutorflow.modules.students.domain import StudentError
from tutorflow.modules.students.router import student_problem
from tutorflow.monitoring import monitoring_router
from tutorflow.observability.http import RequestObservability
from tutorflow.observability.logging import configure_logging
from tutorflow.observability.metrics import process_metrics


# Pydantic qualifies colliding class names with their Python module. These
# two identifiers are already part of the published OpenAPI contract.
PUBLISHED_SCHEMA_NAMES = (
    "app__modules__assignments__presentation__http__schemas__AssignmentView",
    "app__modules__students__presentation__http__responsibilities_router__AssignmentView",
)

type JsonValue = str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]


def preserve_schema_names(schema: dict[str, Any]) -> None:
    components = schema.get("components", {}).get("schemas", {})
    aliases = {}

    for published in PUBLISHED_SCHEMA_NAMES:
        current = "tutorflow__" + published.removeprefix("app__")

        if published.endswith("__responsibilities_router__AssignmentView"):
            current = "tutorflow__modules__students__responsibility_router__AssignmentView"

        if current in components:
            if published in components:
                raise ValueError(f"OpenAPI schema collision: {published}")

            components[published] = components.pop(current)
            aliases[f"#/components/schemas/{current}"] = f"#/components/schemas/{published}"


    def rewrite(value: JsonValue) -> None:
        if isinstance(value, dict):
            if isinstance(reference := value.get("$ref"), str) and reference in aliases:
                value["$ref"] = aliases[reference]

            for child in value.values():
                rewrite(child)
        elif isinstance(value, list):
            for child in value:
                rewrite(child)


    rewrite(schema)


class TutorFlowAPI(FastAPI):
    def openapi(self) -> dict[str, Any]:
        schema = super().openapi()

        register_problem_schemas(schema)
        preserve_schema_names(schema)

        return schema


class HealthStatus(BaseModel):
    status: Literal["ok"] = "ok"


@cache
def expected_revisions() -> set[str]:
    root = Path.cwd()
    config = Config(str(root / "alembic.ini"))

    config.set_main_option("script_location", str(root / "migrations"))

    return set(ScriptDirectory.from_config(config).get_heads())


@asynccontextmanager
async def application_lifespan(application: FastAPI) -> AsyncGenerator[None]:
    if application.state.owns_services:
        application.state.services_lock = Lock()

    try:
        yield
    finally:
        if application.state.owns_services:
            async with application.state.services_lock:
                services = application.state.services
                application.state.services = None

                if services is not None:
                    await services.aclose()


def create_app(services: Services | None = None) -> FastAPI:
    configure_logging()

    metrics = services.metrics if services is not None else process_metrics()
    application = TutorFlowAPI(
        title="TutorFlow API", responses=PROBLEM_RESPONSES, lifespan=application_lifespan
    )
    application.state.services = services
    application.state.owns_services = services is None
    application.state.services_lock = Lock()

    application.include_router(router)
    application.include_router(monitoring_router(metrics, resolve_services))


    @application.get("/health")
    async def health() -> HealthStatus:
        return HealthStatus()


    @application.get("/ready")
    async def ready(request: Request) -> HealthStatus:
        try:
            async with (await resolve_services(request)).engine.connect() as connection:
                revisions = set(
                    await connection.scalars(text("SELECT version_num FROM alembic_version"))
                )
        except HTTPException, SQLAlchemyError:
            raise HTTPException(503, "database_unavailable") from None

        if revisions != await to_thread(expected_revisions):
            raise HTTPException(503, "database_schema_not_ready")

        return HealthStatus()


    application.add_exception_handler(StarletteHTTPException, http_problem)
    application.add_exception_handler(RequestValidationError, validation_problem)
    application.add_exception_handler(IdentityError, identity_problem)
    application.add_exception_handler(StudentError, student_problem)
    application.add_exception_handler(GroupError, group_problem)
    application.add_exception_handler(LessonError, lesson_problem)
    application.add_exception_handler(AssignmentError, assignment_problem)


    @application.middleware("http")
    async def prevent_api_caching(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)

        if request.url.path.startswith(f"{PREFIX}/"):
            response.headers["Cache-Control"] = "no-store"

        return response


    assignment_policy = (
        services.assignments.policy if services is not None else AssignmentSettings().policy
    )
    http_settings = HttpSettings()
    application.state.self_booking_enabled = http_settings.self_booking_enabled
    assignment_json_limit = http_settings.max_assignment_json_bytes

    application.add_middleware(
        RequestBodyLimit,
        max_bytes=http_settings.max_request_body_bytes,
        route_limits={
            ("POST", f"{PREFIX}/paper-submissions"): http_settings.max_paper_json_bytes,
            ("POST", f"{PREFIX}/assignment-agent/prepare"): assignment_json_limit,
            ("POST", f"{PREFIX}/assignment-files"): assignment_policy.max_file_bytes,
            ("POST", f"{PREFIX}/assignment-questions"): assignment_json_limit,
            ("POST", f"{PREFIX}/assignment-tests"): assignment_json_limit,
        },
        route_prefix_limits={
            ("PUT", f"{PREFIX}/works/"): assignment_json_limit,
            ("PUT", f"{PREFIX}/assignment-questions/"): assignment_json_limit,
            ("PUT", f"{PREFIX}/assignment-tests/"): assignment_json_limit,
        },
    )
    application.add_middleware(RequestObservability, metrics=metrics)

    return application


app = create_app()
