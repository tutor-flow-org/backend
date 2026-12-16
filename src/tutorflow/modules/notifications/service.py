"""Лента событий кабинета, построенная из сохранённых фактов учебного процесса."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from tutorflow.modules.identity import Actor


HISTORY_WINDOW = timedelta(days=14)
FEED_LIMIT = 50


class NotificationKind(StrEnum):
    LESSON_REMINDER = "lesson_reminder"
    LESSON_RESCHEDULED = "lesson_rescheduled"
    LESSON_CANCELLED = "lesson_cancelled"
    WORK_ASSIGNED = "work_assigned"
    RESULT_PUBLISHED = "result_published"


@dataclass(frozen=True)
class Notification:
    id: str
    kind: NotificationKind
    title: str
    happened_at: datetime
    card_id: UUID | None = None
    lesson_id: UUID | None = None
    starts_at: datetime | None = None
    work_id: UUID | None = None


class NotificationFeed(Protocol):
    async def list(self, actor: Actor) -> list[Notification]: ...


def lesson_change(
    *,
    revision_id: UUID,
    lesson_id: UUID,
    card_id: UUID | None,
    happened_at: datetime,
    title: str,
    previous_start: datetime,
    starts_at: datetime,
    was_cancelled: bool,
    cancelled: bool,
) -> Notification | None:
    if cancelled and not was_cancelled:
        kind = NotificationKind.LESSON_CANCELLED
    elif not cancelled and previous_start != starts_at:
        kind = NotificationKind.LESSON_RESCHEDULED
    else:
        return None

    return Notification(
        f"lesson-change:{revision_id}", kind, title, happened_at, card_id, lesson_id, starts_at
    )


def feed(items: list[Notification]) -> list[Notification]:
    # Один участник может смотреть несколько карточек одного группового занятия.
    # Порядок выбора ссылки при совпадении события остаётся стабильным.
    ordered = sorted(
        items, key=lambda item: (item.happened_at, item.id, str(item.card_id)), reverse=True
    )
    unique: dict[str, Notification] = {}

    for item in ordered:
        unique.setdefault(item.id, item)

    return list(unique.values())[:FEED_LIMIT]
