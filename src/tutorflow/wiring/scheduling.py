"""Сборка расписания, серий и записи с общими политиками и часами."""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from tutorflow.integrations.scheduling import (
    PostgresAvailabilityUnitOfWork,
    PostgresLessonsUnitOfWork,
    PostgresSeriesUnitOfWork,
)
from tutorflow.modules.scheduling.application.services.availability_access import (
    AvailabilityRuntime,
)
from tutorflow.modules.scheduling.application.services.availability_bookings import BookingService
from tutorflow.modules.scheduling.application.services.availability_collection import (
    AvailabilityServices,
)
from tutorflow.modules.scheduling.application.services.availability_publications import (
    PublicationService,
)
from tutorflow.modules.scheduling.application.services.availability_slots import (
    AvailabilitySlotService,
)
from tutorflow.modules.scheduling.application.services.lesson_cancellation import (
    LessonCancellationService,
)
from tutorflow.modules.scheduling.application.services.lesson_changes import LessonChangeService
from tutorflow.modules.scheduling.application.services.lesson_collection import LessonServices
from tutorflow.modules.scheduling.application.services.lesson_completion import (
    LessonCompletionService,
)
from tutorflow.modules.scheduling.application.services.lesson_creation import LessonCreationService
from tutorflow.modules.scheduling.application.services.lesson_preferences import (
    TeachingPreferencesService,
)
from tutorflow.modules.scheduling.application.services.lesson_queries import LessonQueryService
from tutorflow.modules.scheduling.application.services.lesson_replies import LessonReplyService
from tutorflow.modules.scheduling.application.services.lesson_requests import LessonRequestService
from tutorflow.modules.scheduling.application.services.series_access import SeriesRuntime
from tutorflow.modules.scheduling.application.services.series_changes import SeriesChangeService
from tutorflow.modules.scheduling.application.services.series_collection import SeriesServices
from tutorflow.modules.scheduling.application.services.series_creation import SeriesCreationService
from tutorflow.modules.scheduling.application.services.series_materialization import (
    SeriesMaterializer,
)
from tutorflow.modules.scheduling.application.services.series_pauses import SeriesPauseService
from tutorflow.modules.scheduling.application.services.series_queries import (
    SeriesCalendarPreparation,
    SeriesQueryService,
)
from tutorflow.modules.scheduling.application.services.series_replies import SeriesReplyService
from tutorflow.modules.scheduling.application.services.student_hours import StudentHoursService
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
