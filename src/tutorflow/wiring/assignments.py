"""Сборка банка заданий, тестов и назначенных работ."""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from tutorflow.integrations.assignments import PostgresWorkUnitOfWork
from tutorflow.modules.assignments.application.services.assignments import AssignmentService
from tutorflow.modules.assignments.application.services.tests import TestService
from tutorflow.modules.assignments.application.services.work import WorkService
from tutorflow.modules.assignments.infrastructure.persistence.test_unit_of_work import (
    PostgresTestsUnitOfWork,
)
from tutorflow.modules.assignments.infrastructure.persistence.unit_of_work import (
    PostgresAssignmentsUnitOfWork,
)
from tutorflow.modules.assignments.infrastructure.settings import AssignmentSettings
from tutorflow.modules.assignments.infrastructure.validation import SafeFileValidator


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
