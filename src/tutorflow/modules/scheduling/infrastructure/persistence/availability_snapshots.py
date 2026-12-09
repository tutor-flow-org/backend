"""Явное представление публикаций и персональных часов в JSON без HTTP-схем."""

from datetime import datetime
from decimal import Decimal
from typing import TypedDict
from uuid import UUID

from tutorflow.modules.scheduling.application.availability_contracts import StudentHours
from tutorflow.modules.scheduling.domain.availability import (
    AvailabilityAudience,
    AvailabilityPublication,
    BookingMode,
    TimeWindow,
)
from tutorflow.modules.scheduling.domain.values import LessonPrice
from tutorflow.modules.scheduling.infrastructure.persistence.series_snapshots import (
    RuleSnapshot,
    rule_from_snapshot,
    rule_snapshot,
)


class WindowSnapshot(TypedDict):
    starts_at: str
    ends_at: str
    recurrence: RuleSnapshot | None


class AudienceSnapshot(TypedDict):
    all_connected: bool
    card_ids: list[str]
    group_ids: list[str]


class PublicationSnapshot(TypedDict):
    schema: int
    id: str
    teacher_id: str
    windows: list[WindowSnapshot]
    timezone: str
    duration_minutes: int
    step_minutes: int
    break_minutes: int
    price: str
    mode: str
    audience: AudienceSnapshot
    version: int
    active: bool
    lesson_id: str | None
    lesson_version: int | None


class HoursSnapshot(TypedDict):
    free: list[WindowSnapshot]
    busy: list[WindowSnapshot]


def window_snapshot(window: TimeWindow) -> WindowSnapshot:
    return {
        "starts_at": window.starts_at.isoformat(),
        "ends_at": window.ends_at.isoformat(),
        "recurrence": rule_snapshot(window.recurrence) if window.recurrence else None,
    }


def window_value(value: WindowSnapshot) -> TimeWindow:
    return TimeWindow(
        datetime.fromisoformat(value["starts_at"]),
        datetime.fromisoformat(value["ends_at"]),
        rule_from_snapshot(value["recurrence"]) if value["recurrence"] else None,
    )


def publication_snapshot(publication: AvailabilityPublication) -> PublicationSnapshot:
    return {
        "schema": 1,
        "id": str(publication.id),
        "teacher_id": str(publication.teacher_id),
        "windows": [window_snapshot(window) for window in publication.windows],
        "timezone": publication.timezone,
        "duration_minutes": publication.duration_minutes,
        "step_minutes": publication.step_minutes,
        "break_minutes": publication.break_minutes,
        "price": str(publication.price.amount),
        "mode": publication.mode,
        "audience": {
            "all_connected": publication.audience.all_connected,
            "card_ids": [str(item) for item in publication.audience.card_ids],
            "group_ids": [str(item) for item in publication.audience.group_ids],
        },
        "version": publication.version,
        "active": publication.active,
        "lesson_id": str(publication.lesson_id) if publication.lesson_id else None,
        "lesson_version": publication.lesson_version,
    }


def publication_value(value: PublicationSnapshot) -> AvailabilityPublication:
    if value["schema"] != 1:
        raise ValueError("Неизвестная версия публикации")

    audience = value["audience"]

    return AvailabilityPublication(
        UUID(value["id"]),
        UUID(value["teacher_id"]),
        tuple(window_value(window) for window in value["windows"]),
        value["timezone"],
        value["duration_minutes"],
        value["step_minutes"],
        value["break_minutes"],
        LessonPrice(Decimal(value["price"])),
        BookingMode(value["mode"]),
        AvailabilityAudience(
            audience["all_connected"],
            tuple(UUID(item) for item in audience["card_ids"]),
            tuple(UUID(item) for item in audience["group_ids"]),
        ),
        value["version"],
        value["active"],
        UUID(value["lesson_id"]) if value["lesson_id"] else None,
        value["lesson_version"],
    )


def hours_snapshot(hours: StudentHours) -> HoursSnapshot:
    return {
        "free": [window_snapshot(window) for window in hours.free],
        "busy": [window_snapshot(window) for window in hours.busy],
    }
