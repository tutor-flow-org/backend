"""Сборка сценариев из PostgreSQL-репозиториев и внешних адаптеров."""

from asyncio import TaskGroup
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from tutorflow.config import NotificationSettings, Settings
from tutorflow.database import postgres_engine
from tutorflow.integrations.groups import build_groups
from tutorflow.integrations.notifications import PostgresNotificationFeed
from tutorflow.modules.assignments.application.bank import AssignmentService
from tutorflow.modules.assignments.application.tests import TestService
from tutorflow.modules.assignments.application.work import WorkService
from tutorflow.modules.assignments.infrastructure.validation import SafeFileValidator
from tutorflow.modules.groups.service import GroupService
from tutorflow.modules.identity.delivery import ConfiguredDelivery
from tutorflow.modules.identity.domain import IdentityPolicy
from tutorflow.modules.identity.router import LOCAL_SESSION_COOKIE, SECURE_SESSION_COOKIE
from tutorflow.modules.identity.security import ArgonPasswords, PasswordHashingSettings
from tutorflow.modules.identity.service import CodeDelivery
from tutorflow.modules.scheduling.application.availability_service import (
    AvailabilityServices,
)
from tutorflow.modules.scheduling.application.calendar import Calendar
from tutorflow.modules.scheduling.application.lesson_service import LessonServices
from tutorflow.modules.scheduling.application.series_service import SeriesServices
from tutorflow.modules.scheduling.domain.availability_policy import AvailabilityPolicy
from tutorflow.modules.scheduling.domain.policies import LessonPolicy, SeriesPolicy
from tutorflow.modules.scheduling.infrastructure.repository import PostgresCalendarRepository
from tutorflow.modules.students.children import ChildAccountService
from tutorflow.modules.students.domain import AdultAccessPolicy, StudentPolicy
from tutorflow.modules.students.service import (
    AdultServices,
    StudentServices,
)
from tutorflow.observability.metrics import Metrics, process_metrics
from tutorflow.wiring.assignments import build_assignments
from tutorflow.wiring.identity import IdentityServices, build_identity
from tutorflow.wiring.scheduling import build_scheduling
from tutorflow.wiring.students import build_students


@dataclass(frozen=True)
class Services:
    identity: IdentityServices
    calendar: Calendar
    secure_cookie: bool
    engine: AsyncEngine
    metrics: Metrics
    students: StudentServices
    adults: AdultServices
    children: ChildAccountService
    groups: GroupService
    lessons: LessonServices
    series: SeriesServices
    availability: AvailabilityServices
    assignments: AssignmentService
    tests: TestService
    works: WorkService
    notifications: PostgresNotificationFeed
    passwords: ArgonPasswords
    file_validator: SafeFileValidator

    async def close_workers(self) -> None:
        async with TaskGroup() as tasks:
            tasks.create_task(self.passwords.aclose())
            tasks.create_task(self.file_validator.aclose())

    async def aclose(self) -> None:
        """Только владелец контейнера и его engine вызывает этот метод."""

        try:
            await self.close_workers()
        finally:
            await self.engine.dispose()

    @property
    def cookie_name(self) -> str:
        return SECURE_SESSION_COOKIE if self.secure_cookie else LOCAL_SESSION_COOKIE


def now_utc() -> datetime:
    return datetime.now(UTC)


async def build_services(
    engine: AsyncEngine,
    secret: bytes,
    delivery: CodeDelivery,
    *,
    secure_cookie: bool,
    metrics: Metrics | None = None,
    identity_policy: IdentityPolicy | None = None,
    password_hashing: PasswordHashingSettings | None = None,
    student_policy: StudentPolicy | None = None,
    adult_policy: AdultAccessPolicy | None = None,
    lesson_policy: LessonPolicy | None = None,
    series_policy: SeriesPolicy | None = None,
    availability_policy: AvailabilityPolicy | None = None,
    lesson_clock: Callable[[], datetime] | None = None,
) -> Services:
    metrics = metrics or Metrics()

    async with AsyncExitStack() as resources:
        passwords = ArgonPasswords(password_hashing)

        resources.push_async_callback(passwords.aclose)

        validator = SafeFileValidator()

        resources.push_async_callback(validator.aclose)

        identity, rate_limits = await build_identity(
            engine, secret, delivery, metrics, identity_policy, passwords, now_utc
        )
        students, adults, children = build_students(
            engine,
            secret,
            identity.registration,
            rate_limits,
            student_policy,
            adult_policy,
            now_utc,
        )
        lessons, series, availability = build_scheduling(
            engine, lesson_policy, series_policy, availability_policy, lesson_clock or now_utc
        )
        assignments, tests, works = build_assignments(engine, now_utc, validator)

        services = Services(
            identity=identity,
            calendar=Calendar(PostgresCalendarRepository(engine)),
            secure_cookie=secure_cookie,
            engine=engine,
            metrics=metrics,
            students=students,
            adults=adults,
            children=children,
            groups=build_groups(engine),
            lessons=lessons,
            series=series,
            availability=availability,
            assignments=assignments,
            tests=tests,
            works=works,
            notifications=PostgresNotificationFeed(
                engine,
                lesson_clock or now_utc,
                timedelta(hours=NotificationSettings().reminder_hours),
            ),
            passwords=passwords,
            file_validator=validator,
        )

        resources.pop_all()

        return services


async def services_from_environment() -> Services:
    settings = Settings.model_validate({})

    engine = postgres_engine(settings.database_url.get_secret_value())

    try:
        return await build_services(
            engine,
            settings.identity_secret.get_secret_value(),
            ConfiguredDelivery(settings.delivery),
            secure_cookie=settings.secure_cookie,
            metrics=process_metrics(),
            identity_policy=settings.policy,
            password_hashing=settings.password_hashing,
        )
    except BaseException:
        await engine.dispose()

        raise
