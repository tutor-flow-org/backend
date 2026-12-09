"""Сборка банка заданий, тестов и назначенных работ."""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from app.integrations.assignments import PostgresWorkUnitOfWork
from app.modules.assignments.application.services.assignments import AssignmentService
from app.modules.assignments.application.services.tests import TestService
from app.modules.assignments.application.services.work import WorkService
from app.modules.assignments.infrastructure.persistence.test_unit_of_work import (
    PostgresTestsUnitOfWork,
)
from app.modules.assignments.infrastructure.persistence.unit_of_work import (
    PostgresAssignmentsUnitOfWork,
)
from app.modules.assignments.infrastructure.settings import AssignmentSettings
from app.modules.assignments.infrastructure.validation import SafeFileValidator


def build_assignments(
    engine: AsyncEngine,
    now_utc: Callable[[], datetime],
) -> tuple[AssignmentService, TestService, WorkService]:
    return (
        AssignmentService(
            PostgresAssignmentsUnitOfWork(engine),
            AssignmentSettings().policy,
            SafeFileValidator(),
        ),
        TestService(PostgresTestsUnitOfWork(engine)),
        WorkService(PostgresWorkUnitOfWork(engine), now_utc),
    )
