"""Регистрация таблиц модулей для Alembic."""

from tutorflow.database import metadata
from tutorflow.modules.assignments.infrastructure.persistence.models import AssignmentRow
from tutorflow.modules.assignments.infrastructure.persistence.test_models import InteractiveTestRow
from tutorflow.modules.assignments.infrastructure.persistence.work_models import WorkRow
from tutorflow.modules.groups.models import GroupModel
from tutorflow.modules.identity.models import AccountModel
from tutorflow.modules.scheduling.infrastructure.models import CalendarBlock
from tutorflow.modules.scheduling.infrastructure.persistence.availability_models import (
    AvailabilityRow,
)
from tutorflow.modules.scheduling.infrastructure.persistence.change_requests import (
    LessonChangeRequestRow,
)
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_models import LessonRow
from tutorflow.modules.scheduling.infrastructure.persistence.series_models import SeriesRow
from tutorflow.modules.students.models import StudentCardModel


registered_models = (
    AccountModel,
    CalendarBlock,
    StudentCardModel,
    GroupModel,
    LessonRow,
    AvailabilityRow,
    LessonChangeRequestRow,
    SeriesRow,
    AssignmentRow,
    InteractiveTestRow,
    WorkRow,
)
target_metadata = metadata
