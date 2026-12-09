"""Команды, результаты и порты доступности."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from tutorflow.modules.scheduling.application.series_contracts import SeriesTransaction
from tutorflow.modules.scheduling.domain.availability import (
    AvailabilityAudience,
    AvailabilityPublication,
    BookingMode,
    BusyInterval,
    TimeWindow,
)
from tutorflow.modules.scheduling.domain.bookings import Booking
from tutorflow.modules.scheduling.domain.values import LessonPrice


@dataclass(frozen=True)
class PublicationDraft:
    windows: tuple[TimeWindow, ...]
    timezone: str
    duration_minutes: int | None
    step_minutes: int | None
    break_minutes: int
    price: LessonPrice
    mode: BookingMode
    audience: AvailabilityAudience


@dataclass(frozen=True)
class StudentHours:
    card_id: UUID
    version: int = 0
    free: tuple[TimeWindow, ...] = ()
    busy: tuple[TimeWindow, ...] = ()


class AvailabilityRepository(Protocol):
    async def find_publication(
        self, publication_id: UUID, teacher_id: UUID
    ) -> AvailabilityPublication | None: ...

    async def publications(
        self, teacher_id: UUID, limit: int, after_id: UUID | None = None
    ) -> list[AvailabilityPublication]: ...

    async def save_publication(self, publication: AvailabilityPublication) -> None: ...

    async def invalidate(self, publication_id: UUID) -> None: ...

    async def expire(self, teacher_id: UUID, now: datetime) -> None: ...

    async def find_booking(
        self, booking_id: UUID, teacher_id: UUID, card_id: UUID | None = None
    ) -> Booking | None: ...

    async def find_replay(
        self, teacher_id: UUID, card_id: UUID, request_id: UUID
    ) -> Booking | None: ...

    async def pending_for_card(self, teacher_id: UUID, card_id: UUID) -> bool: ...

    async def bookings(
        self, teacher_id: UUID, card_id: UUID | None, after_id: UUID | None, limit: int
    ) -> list[Booking]: ...

    async def save_booking(self, booking: Booking) -> None: ...

    async def busy(
        self,
        teacher_id: UUID,
        start: datetime,
        end: datetime,
        now: datetime,
        limit: int,
        exclude_booking: UUID | None = None,
        exclude_lesson: UUID | None = None,
    ) -> tuple[BusyInterval, ...]: ...

    async def hours(self, card_id: UUID) -> StudentHours: ...

    async def save_hours(self, hours: StudentHours) -> None: ...


@dataclass(frozen=True)
class AvailabilityTransaction(SeriesTransaction):
    availability: AvailabilityRepository


class AvailabilityUnitOfWork(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[AvailabilityTransaction]: ...
