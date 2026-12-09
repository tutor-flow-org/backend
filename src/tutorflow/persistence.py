"""Регистрация таблиц модулей для Alembic."""

from tutorflow.modules.assignments.infrastructure.persistence.models import AssignmentsBase
from tutorflow.modules.assignments.infrastructure.persistence.test_models import InteractiveTestRow
from tutorflow.modules.assignments.infrastructure.persistence.work_models import WorkRow
from tutorflow.modules.groups.infrastructure.persistence.models import GroupsBase
from tutorflow.modules.identity.infrastructure.persistence.models import IdentityBase
from tutorflow.modules.scheduling.infrastructure.models import SchedulingBase
from tutorflow.modules.scheduling.infrastructure.persistence.availability_models import (
    AvailabilityRow,
)
from tutorflow.modules.scheduling.infrastructure.persistence.change_requests import (
    LessonChangeRequestRow,
)
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_models import LessonsBase
from tutorflow.modules.scheduling.infrastructure.persistence.series_models import SeriesBase
from tutorflow.modules.students.infrastructure.persistence.adult_models import AdultAccessBase
from tutorflow.modules.students.infrastructure.persistence.models import StudentsBase
from tutorflow.shared.infrastructure.database import metadata


model_bases = (
    IdentityBase,
    SchedulingBase,
    StudentsBase,
    AdultAccessBase,
    GroupsBase,
    LessonsBase,
    AvailabilityRow,
    LessonChangeRequestRow,
    SeriesBase,
    AssignmentsBase,
    InteractiveTestRow,
    WorkRow,
)
target_metadata = metadata
