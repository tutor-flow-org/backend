"""Собранные сценарии публикации времени, записи и собственных часов ученика."""

from dataclasses import dataclass

from tutorflow.modules.scheduling.application.services.availability_bookings import BookingService
from tutorflow.modules.scheduling.application.services.availability_publications import (
    PublicationService,
)
from tutorflow.modules.scheduling.application.services.availability_slots import (
    AvailabilitySlotService,
)
from tutorflow.modules.scheduling.application.services.student_hours import StudentHoursService
from tutorflow.modules.scheduling.domain.policies import LessonPolicy


@dataclass(frozen=True)
class AvailabilityServices:
    publications: PublicationService
    slots: AvailabilitySlotService
    bookings: BookingService
    hours: StudentHoursService
    policy: LessonPolicy
