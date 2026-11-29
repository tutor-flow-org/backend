"""Регистрация таблиц модулей для Alembic."""

from app.modules.assignments.infrastructure.persistence.models import AssignmentsBase
from app.modules.assignments.infrastructure.persistence.test_models import InteractiveTestRow
from app.modules.assignments.infrastructure.persistence.work_models import WorkRow
from app.modules.groups.infrastructure.persistence.models import GroupsBase
from app.modules.identity.infrastructure.persistence.models import IdentityBase
from app.modules.scheduling.infrastructure.models import SchedulingBase
from app.modules.scheduling.infrastructure.persistence.availability_models import AvailabilityRow
from app.modules.scheduling.infrastructure.persistence.change_requests import LessonChangeRequestRow
from app.modules.scheduling.infrastructure.persistence.lesson_models import LessonsBase
from app.modules.scheduling.infrastructure.persistence.series_models import SeriesBase
from app.modules.students.infrastructure.persistence.adult_models import AdultAccessBase
from app.modules.students.infrastructure.persistence.models import StudentsBase
from app.shared.infrastructure.database import metadata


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
