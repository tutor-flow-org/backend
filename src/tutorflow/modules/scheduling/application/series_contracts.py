"""Команды регулярного расписания, результаты подготовки и сведения о последствиях."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from tutorflow.modules.scheduling.application.lesson_contracts import LessonDraft, LessonRevision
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
