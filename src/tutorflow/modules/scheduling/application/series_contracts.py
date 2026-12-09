"""Команды, результаты и порты серий."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from tutorflow.modules.scheduling.application.lesson_contracts import (
    LessonDraft,
    LessonRevision,
    LessonTransaction,
)
from tutorflow.modules.scheduling.domain.recurrence import (
    RecurrenceConflict,
    RecurrenceDraft,
    RecurrenceRule,
)
from tutorflow.modules.scheduling.domain.series import LessonSeries, SeriesImpact, SeriesOccurrence


@dataclass(frozen=True)
class SeriesCreate:
    rule: RecurrenceRule | RecurrenceDraft
    lesson: LessonDraft | None = None
    source_lesson_id: UUID | None = None
    source_version: int | None = None
    request_id: UUID | None = None


@dataclass(frozen=True)
class SeriesChange:
    expected_version: int
    effective_at: datetime | None = None
    rule: RecurrenceRule | RecurrenceDraft | None = None
    lesson: LessonDraft | None = None
    refresh_group: bool = False
    overwrite_exceptions: bool = False
    allow_confirmed: bool = False
    preview: bool = False


@dataclass(frozen=True)
class SeriesResult:
    series: LessonSeries
    observed_at: datetime
    impact: SeriesImpact = SeriesImpact()
    conflicts: tuple[RecurrenceConflict, ...] = ()


@dataclass(frozen=True)
class SeriesRevision:
    id: UUID
    actor_id: UUID
    happened_at: datetime
    kind: str
    series: LessonSeries


@dataclass(frozen=True)
class SavedSeriesRequest:
    fingerprint: str
    series: LessonSeries


@dataclass(frozen=True)
class OwnSeriesResult:
    result: SeriesResult
    card_id: UUID
    can_reply: bool


@dataclass(frozen=True)
class PreparedOccurrence:
    occurrence: SeriesOccurrence
    fingerprint: str
    revision: LessonRevision


@dataclass(frozen=True)
class OccurrenceState:
    lesson_id: UUID
    segment_id: UUID
    local_date: date
    starts_at: datetime
    customized: bool
    suppressed: bool


class SeriesRepository(Protocol):
    async def find(
        self, series_id: UUID, teacher_id: UUID, *, lock: bool = False
    ) -> LessonSeries | None: ...

    async def find_request(
        self, teacher_id: UUID, request_id: UUID
    ) -> SavedSeriesRequest | None: ...

    async def add(
        self, series: LessonSeries, request_id: UUID | None, fingerprint: str
    ) -> bool: ...

    async def save(self, series: LessonSeries) -> None: ...

    async def list_series(
        self,
        teacher_id: UUID,
        limit: int,
        after_id: UUID | None = None,
        card_id: UUID | None = None,
    ) -> list[LessonSeries]: ...

    async def occurrences(
        self,
        series_id: UUID,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 1001,
    ) -> list[SeriesOccurrence]: ...

    async def preparation_state(
        self,
        series: LessonSeries,
        start: datetime,
        end: datetime,
        limit: int,
    ) -> list[OccurrenceState] | None: ...

    async def link(self, occurrence: SeriesOccurrence) -> None: ...

    async def add_prepared(self, items: list[PreparedOccurrence]) -> None: ...

    async def retire(self, lesson_id: UUID) -> None: ...

    async def set_customized(self, lesson_id: UUID, customized: bool) -> None: ...

    async def set_suppressed(self, lesson_id: UUID, suppressed: bool) -> None: ...

    async def response_overrides(self, series_id: UUID, card_id: UUID) -> set[UUID]: ...

    async def append_revision(self, revision: SeriesRevision) -> None: ...

    async def history(
        self, series_id: UUID, after_id: UUID | None, limit: int
    ) -> list[SeriesRevision]: ...


@dataclass(frozen=True)
class SeriesTransaction(LessonTransaction):
    series: SeriesRepository


class SeriesUnitOfWork(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[SeriesTransaction]: ...
