"""Сборка расписания, серий и записи с общими политиками и часами."""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from tutorflow.integrations.scheduling import (
    PostgresAvailabilityUnitOfWork,
    PostgresLessonsUnitOfWork,
    PostgresSeriesUnitOfWork,
)
from tutorflow.modules.scheduling.application.availability_service import (
    AvailabilityRuntime,
    AvailabilityServices,
    AvailabilitySlotService,
    BookingService,
    PublicationService,
    StudentHoursService,
)
from tutorflow.modules.scheduling.application.lesson_service import (
    LessonCancellationService,
    LessonChangeService,
    LessonCompletionService,
    LessonCreationService,
    LessonPaymentService,
    LessonQueryService,
    LessonReplyService,
    LessonRequestService,
    LessonServices,
    TeachingPreferencesService,
)
from tutorflow.modules.scheduling.application.series_service import (
    SeriesCalendarPreparation,
    SeriesChangeService,
    SeriesCreationService,
    SeriesMaterializer,
    SeriesPauseService,
    SeriesQueryService,
    SeriesReplyService,
    SeriesRuntime,
    SeriesServices,
)
from tutorflow.modules.scheduling.domain.availability_policy import AvailabilityPolicy
from tutorflow.modules.scheduling.domain.policies import LessonPolicy, SeriesPolicy
from tutorflow.modules.scheduling.infrastructure.settings import (
    AvailabilitySettings,
    LessonSettings,
    SeriesSettings,
)


def build_scheduling(
    engine: AsyncEngine,
    lesson_policy: LessonPolicy | None,
    series_policy: SeriesPolicy | None,
    availability_policy: AvailabilityPolicy | None,
    lesson_clock: Callable[[], datetime],
) -> tuple[LessonServices, SeriesServices, AvailabilityServices]:
    lesson_policy = lesson_policy or LessonSettings().policy
    series_policy = series_policy or SeriesSettings().policy
    series_runtime = SeriesRuntime(
        PostgresSeriesUnitOfWork(engine),
        lesson_policy,
        series_policy,
        lesson_clock,
        SeriesMaterializer(series_policy),
    )
    series = SeriesServices(
        SeriesCreationService(series_runtime),
        SeriesChangeService(series_runtime),
        SeriesPauseService(series_runtime),
        SeriesQueryService(series_runtime),
        SeriesReplyService(series_runtime),
        SeriesCalendarPreparation(series_runtime),
        lesson_policy,
    )
    lesson_persistence = PostgresLessonsUnitOfWork(engine)
    changes = LessonChangeService(lesson_persistence, lesson_policy, lesson_clock)
    cancellation = LessonCancellationService(lesson_persistence, lesson_policy, lesson_clock)
    lessons = LessonServices(
        LessonCreationService(lesson_persistence, lesson_policy, lesson_clock),
        changes,
        LessonQueryService(lesson_persistence, lesson_policy, lesson_clock, series.calendar),
        LessonReplyService(lesson_persistence, lesson_clock),
        TeachingPreferencesService(lesson_persistence, lesson_policy),
        lesson_policy,
        cancellation,
        LessonRequestService(
            lesson_persistence, lesson_policy, lesson_clock, changes, cancellation
        ),
        LessonCompletionService(lesson_persistence, lesson_policy, lesson_clock, series.calendar),
        LessonPaymentService(lesson_persistence, lesson_policy),
    )

    availability_runtime = AvailabilityRuntime(
        PostgresAvailabilityUnitOfWork(engine),
        availability_policy or AvailabilitySettings().policy,
        lesson_policy,
        series_runtime,
        lesson_clock,
    )
    slots = AvailabilitySlotService(availability_runtime)
    availability = AvailabilityServices(
        PublicationService(availability_runtime),
        slots,
        BookingService(availability_runtime, slots, changes),
        StudentHoursService(availability_runtime, slots),
        lesson_policy,
    )

    return lessons, series, availability
