"""Точные цены, ограниченный текст и момент занятия в выбранном часовом поясе."""

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tutorflow.modules.scheduling.domain.exceptions import LessonError


PRICE_QUANTUM = Decimal("0.01")
MAX_PRICE = Decimal("9999999999.99")
TEXT_MAX_LENGTH = 4000
TITLE_MAX_LENGTH = 200
TIMEZONE_MAX_LENGTH = 80
MEETING_URL_MAX_LENGTH = 2048


def lesson_meeting_url(value: str | None) -> str | None:
    if value is None:
        return None

    value = value.strip()

    if not value:
        return None

    try:
        if len(value) > MEETING_URL_MAX_LENGTH or any(
            char.isspace() or not char.isprintable() or char == "\\" for char in value
        ):
            raise ValueError

        url = urlsplit(value)
        _ = url.port

        if url.scheme not in {"http", "https"} or not url.hostname or "@" in url.netloc:
            raise ValueError

        return value
    except ValueError as error:
        raise LessonError("invalid_lesson_meeting_url") from error


def lesson_text(value: str | None, maximum: int = TEXT_MAX_LENGTH) -> str | None:
    if value is None:
        return None

    value = value.strip()

    if len(value) > maximum or any(not char.isprintable() and char not in "\n\t" for char in value):
        raise LessonError("invalid_lesson_data")

    return value or None


def utc_start(value: datetime, timezone: str) -> datetime:
    try:
        if value.tzinfo is None or value.utcoffset() is None or len(timezone) > TIMEZONE_MAX_LENGTH:
            raise ValueError

        ZoneInfo(timezone)

        return value.astimezone(UTC)
    except (ValueError, OverflowError, ZoneInfoNotFoundError) as error:
        raise LessonError("invalid_lesson_time") from error


@dataclass(frozen=True)
class LessonPrice:
    amount: Decimal

    def __post_init__(self) -> None:
        if not self.amount.is_finite() or not 0 <= self.amount <= MAX_PRICE:
            raise LessonError("invalid_lesson_price")

        normalized = self.amount.quantize(PRICE_QUANTUM)

        if self.amount != normalized:
            raise LessonError("invalid_lesson_price")

        object.__setattr__(self, "amount", normalized)


@dataclass(frozen=True)
class LessonPayment:
    id: UUID
    lesson_id: UUID
    card_id: UUID
    participant_name: str
    starts_at: datetime
    received: LessonPrice
    received_on: date | None = None
    revision: int = 1
    legacy: bool = True
    deleted: bool = False
    lesson_title: str | None = None

    def __post_init__(self) -> None:
        if self.received.amount <= 0:
            raise LessonError("invalid_lesson_price")

    def record_amount(
        self, amount: LessonPrice, received_on: date | None, expected_revision: int | None
    ) -> LessonPayment:
        if self.deleted:
            raise LessonError("lesson_payment_conflict")

        if not self.legacy and received_on is None:
            raise LessonError("lesson_payment_date_required")

        if self.received == amount and self.received_on == received_on:
            return self

        if self.revision != expected_revision:
            raise LessonError("lesson_payment_conflict")

        return replace(self, received=amount, received_on=received_on, revision=self.revision + 1)

    def remove(self, expected_revision: int) -> LessonPayment:
        if self.deleted:
            return self

        if self.revision != expected_revision:
            raise LessonError("lesson_payment_conflict")

        return replace(self, deleted=True, revision=self.revision + 1)


@dataclass(frozen=True)
class LessonReceivable:
    lesson_id: UUID
    card_id: UUID
    participant_name: str
    lesson_title: str | None
    starts_at: datetime
    charged: LessonPrice
    received: Decimal

    @property
    def balance(self) -> Decimal:
        return max(self.charged.amount - self.received, Decimal("0.00"))


class RevisionKind(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    DELETED = "deleted"
    REPLY = "reply"
    CANCELLED = "cancelled"
    RESTORED = "restored"
    COMPLETED = "completed"
