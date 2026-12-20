"""Команды, результаты и порты сценариев занятий."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from tutorflow.modules.groups import LessonGroup, LessonGroups
from tutorflow.modules.identity import Actor
from tutorflow.modules.scheduling.domain.change_requests import LessonChangeRequest
from tutorflow.modules.scheduling.domain.lessons import Lesson
from tutorflow.modules.scheduling.domain.values import (
    LessonPayment,
    LessonPrice,
    LessonReceivable,
    RevisionKind,
)
from tutorflow.modules.students import CardReference, LessonCards


@dataclass(frozen=True)
class ParticipantDraft:
    card_id: UUID
    profile_id: UUID | None = None
    price: LessonPrice | None = None


@dataclass(frozen=True)
class LessonDraft:
    starts_at: datetime
    timezone: str | None = None
    duration_minutes: int | None = None
    participants: tuple[ParticipantDraft, ...] | None = None
    group_id: UUID | None = None
    title: str | None = None
    subject: str | None = None
    delivery_format: str | None = None
    private_notes: str | None = None
    confirmation: bool = False
    request_id: UUID | None = None


@dataclass(frozen=True)
class LessonPatch:
    expected_version: int
    starts_at: datetime | None = None
    timezone: str | None = None
    duration_minutes: int | None = None
    participants: tuple[ParticipantDraft, ...] | None = None
    text_changes: dict[str, str | None] = field(default_factory=dict[str, str | None])
    confirmation: bool | None = None
    reset_confirmations: bool = False


@dataclass(frozen=True)
class TeachingPreferences:
    price: LessonPrice | None = None
    duration_minutes: int | None = None


@dataclass(frozen=True)
class PreferencesPatch:
    price: LessonPrice | None = None
    duration_minutes: int | None = None
    fields: frozenset[str] = frozenset()


@dataclass(frozen=True)
class LessonCursor:
    starts_at: datetime
    id: UUID


@dataclass(frozen=True)
class CalendarWarning:
    code: str
    event_id: UUID


@dataclass(frozen=True)
class LessonResult:
    lesson: Lesson
    observed_at: datetime
    warnings: tuple[CalendarWarning, ...] = ()
    more_warnings: bool = False


@dataclass(frozen=True)
class SavedLessonRequest:
    fingerprint: str
    lesson: Lesson


@dataclass(frozen=True)
class LessonRevision:
    id: UUID
    actor_id: UUID
    happened_at: datetime
    kind: RevisionKind
    lesson: Lesson


@dataclass(frozen=True)
class OwnLesson:
    lesson: Lesson
    card_id: UUID
    can_reply: bool
    now: datetime
    card_archived: bool = False


@dataclass(frozen=True)
class LessonSources:
    commands: tuple[ParticipantDraft, ...]
    cards: dict[UUID, CardReference]
    group: LessonGroup | None
    group_prices: dict[UUID, Decimal]
    preserve_snapshot: bool = False


@dataclass(frozen=True)
class PaymentEntryDraft:
    amount: LessonPrice
    received_on: date | None
    expected_revision: int | None
    expected_balance: Decimal | None = None


@dataclass(frozen=True)
class PaymentMonth:
    month: str
    received: Decimal
    payments: int
    lessons: int


class LessonsRepository(Protocol):
    async def lock_calendar(self, teacher_id: UUID) -> None: ...

    async def find(
        self,
        lesson_id: UUID,
        teacher_id: UUID | None = None,
        *,
        lock: bool = False,
        include_deleted: bool = False,
    ) -> Lesson | None: ...

    async def list_payments(
        self,
        teacher_id: UUID,
        start: datetime | None,
        end: datetime | None,
        after_id: UUID | None,
        limit: int,
        lesson_id: UUID | None = None,
    ) -> list[LessonPayment]: ...

    async def find_payment(self, lesson_id: UUID, card_id: UUID) -> LessonPayment | None: ...

    async def save_payment(self, payment: LessonPayment) -> None: ...

    async def remove_payment(self, lesson_id: UUID, card_id: UUID) -> None: ...

    async def payment_months(self, teacher_id: UUID) -> list[PaymentMonth]: ...

    async def list_payment_history(
        self, teacher_id: UUID, start: date, end: date, after_id: UUID | None, limit: int
    ) -> list[LessonPayment]: ...

    async def find_payment_entry(
        self, lesson_id: UUID, card_id: UUID, payment_id: UUID
    ) -> LessonPayment | None: ...

    async def add_payment_entry(self, payment: LessonPayment) -> bool: ...

    async def save_payment_entry(self, payment: LessonPayment) -> None: ...

    async def list_receivables(
        self,
        teacher_id: UUID,
        after: tuple[datetime, UUID, UUID] | None,
        limit: int,
        lesson_id: UUID | None = None,
    ) -> list[LessonReceivable]: ...

    async def count_unpaid_lessons(self, teacher_id: UUID) -> int: ...

    async def find_request(
        self, teacher_id: UUID, request_id: UUID
    ) -> SavedLessonRequest | None: ...

    async def add(self, lesson: Lesson, request_id: UUID | None, fingerprint: str) -> bool: ...

    async def save(self, lesson: Lesson) -> None: ...

    async def mark_exception(self, lesson_id: UUID) -> None: ...

    async def mark_response_exception(self, lesson_id: UUID, card_id: UUID) -> None: ...

    async def append_revision(self, revision: LessonRevision) -> None: ...

    async def history(
        self, lesson_id: UUID, after_id: UUID | None, limit: int
    ) -> list[LessonRevision]: ...

    async def for_teacher(
        self,
        teacher_id: UUID,
        start: datetime,
        end: datetime,
        cursor: LessonCursor | None,
        limit: int,
        group_id: UUID | None = None,
    ) -> list[Lesson]: ...

    async def for_card(
        self,
        card_id: UUID,
        teacher_id: UUID,
        start: datetime,
        end: datetime,
        cursor: LessonCursor | None,
        limit: int,
        group_id: UUID | None = None,
    ) -> list[Lesson]: ...

    async def unfinished(
        self,
        teacher_id: UUID,
        start: datetime,
        end: datetime,
        now: datetime,
        after_id: UUID | None,
        limit: int,
    ) -> list[Lesson]: ...

    async def warnings(self, lesson: Lesson, limit: int) -> list[CalendarWarning]: ...

    async def preferences(self, teacher_id: UUID) -> TeachingPreferences: ...

    async def save_preferences(
        self, teacher_id: UUID, preferences: TeachingPreferences
    ) -> None: ...


class ChangeRequestsRepository(Protocol):
    async def add(self, request: LessonChangeRequest) -> None: ...

    async def find(self, lesson_id: UUID, request_id: UUID) -> LessonChangeRequest | None: ...

    async def list_for_lesson(
        self, lesson_id: UUID, card_id: UUID | None, after_id: UUID | None, limit: int
    ) -> list[LessonChangeRequest]: ...

    async def save(self, request: LessonChangeRequest) -> None: ...

    async def supersede(self, lesson_id: UUID, version: int) -> None: ...


@dataclass(frozen=True)
class LessonTransaction:
    lessons: LessonsRepository
    cards: LessonCards
    groups: LessonGroups
    requests: ChangeRequestsRepository


class LessonsUnitOfWork(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[LessonTransaction]: ...


class LessonCalendarPreparation(Protocol):
    async def prepare(
        self, actor: Actor, start: datetime, end: datetime, card_id: UUID | None = None
    ) -> None: ...
