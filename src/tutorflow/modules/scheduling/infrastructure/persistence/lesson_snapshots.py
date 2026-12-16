"""Явное преобразование предметного снимка занятия в версионированную JSON-историю."""

from datetime import date, datetime
from decimal import Decimal
from typing import NotRequired, TypedDict
from uuid import UUID

from tutorflow.modules.scheduling.domain.completion import Attendance, LessonOutcome
from tutorflow.modules.scheduling.domain.lessons import (
    Lesson,
    LessonConditions,
    LessonParticipant,
    ReplyState,
)
from tutorflow.modules.scheduling.domain.values import LessonPrice


class ConditionsSnapshot(TypedDict):
    starts_at: str
    timezone: str
    duration_minutes: int
    title: str | None
    subject: str | None
    delivery_format: str | None
    private_notes: str | None


class PriceSnapshot(TypedDict):
    amount: str


class ParticipantSnapshot(TypedDict):
    card_id: str
    name: str
    price: PriceSnapshot
    profile_id: str | None
    profile_subject: str | None
    state: str
    deadline: str | None
    response_by: str | None
    replied_at: str | None
    cancelled: NotRequired[bool]
    cancellation_reason: NotRequired[str | None]
    attendance: NotRequired[str]


class LessonSnapshot(TypedDict):
    id: str
    teacher_id: str
    conditions: ConditionsSnapshot
    participants: list[ParticipantSnapshot]
    group_id: str | None
    group_name: str | None
    confirmation: bool
    version: int
    deleted: bool
    series_id: NotRequired[str | None]
    original_date: NotRequired[str | None]
    cancelled: NotRequired[bool]
    cancellation_reason: NotRequired[str | None]
    outcome: NotRequired[str]
    completion_notes: NotRequired[str | None]
    meeting_url: NotRequired[str | None]


def lesson_snapshot(lesson: Lesson) -> LessonSnapshot:
    conditions = lesson.conditions

    return {
        "id": str(lesson.id),
        "teacher_id": str(lesson.teacher_id),
        "conditions": {
            "starts_at": conditions.starts_at.isoformat(),
            "timezone": conditions.timezone,
            "duration_minutes": conditions.duration_minutes,
            "title": conditions.title,
            "subject": conditions.subject,
            "delivery_format": conditions.delivery_format,
            "private_notes": conditions.private_notes,
        },
        "participants": [
            {
                "card_id": str(item.card_id),
                "name": item.name,
                "price": {"amount": str(item.price.amount)},
                "profile_id": str(item.profile_id) if item.profile_id else None,
                "profile_subject": item.profile_subject,
                "state": item.state.value,
                "deadline": item.deadline.isoformat() if item.deadline else None,
                "response_by": str(item.response_by) if item.response_by else None,
                "replied_at": item.replied_at.isoformat() if item.replied_at else None,
                "cancelled": item.cancelled,
                "cancellation_reason": item.cancellation_reason,
                "attendance": item.attendance.value,
            }
            for item in lesson.participants
        ],
        "group_id": str(lesson.group_id) if lesson.group_id else None,
        "group_name": lesson.group_name,
        "confirmation": lesson.confirmation,
        "version": lesson.version,
        "deleted": lesson.deleted,
        "series_id": str(lesson.series_id) if lesson.series_id else None,
        "original_date": lesson.original_date.isoformat() if lesson.original_date else None,
        "cancelled": lesson.cancelled,
        "cancellation_reason": lesson.cancellation_reason,
        "outcome": lesson.outcome.value,
        "completion_notes": lesson.completion_notes,
        "meeting_url": lesson.meeting_url,
    }


def lesson_from_snapshot(value: LessonSnapshot) -> Lesson:
    conditions = value["conditions"]
    participants = tuple(
        LessonParticipant(
            UUID(item["card_id"]),
            item["name"],
            LessonPrice(Decimal(item["price"]["amount"])),
            UUID(item["profile_id"]) if item["profile_id"] else None,
            item["profile_subject"],
            ReplyState(item["state"]),
            datetime.fromisoformat(item["deadline"]) if item["deadline"] else None,
            UUID(item["response_by"]) if item["response_by"] else None,
            datetime.fromisoformat(item["replied_at"]) if item["replied_at"] else None,
            item.get("cancelled", False),
            item.get("cancellation_reason"),
            Attendance(item.get("attendance", "unmarked")),
        )
        for item in value["participants"]
    )

    return Lesson(
        UUID(value["id"]),
        UUID(value["teacher_id"]),
        LessonConditions(
            datetime.fromisoformat(conditions["starts_at"]),
            conditions["timezone"],
            conditions["duration_minutes"],
            conditions["title"],
            conditions["subject"],
            conditions["delivery_format"],
            conditions["private_notes"],
        ),
        participants,
        UUID(value["group_id"]) if value["group_id"] else None,
        value["group_name"],
        value["confirmation"],
        value["version"],
        value["deleted"],
        UUID(series_id) if (series_id := value.get("series_id")) else None,
        date.fromisoformat(original_date)
        if (original_date := value.get("original_date"))
        else None,
        value.get("cancelled", False),
        value.get("cancellation_reason"),
        LessonOutcome(value.get("outcome", "unrecorded")),
        value.get("completion_notes"),
        value.get("meeting_url"),
    )
