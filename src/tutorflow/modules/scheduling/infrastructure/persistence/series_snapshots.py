"""Версионированное представление календарного правила и истории серии в JSON."""

from datetime import date, datetime, time
from typing import Literal, TypedDict
from uuid import UUID

from tutorflow.modules.scheduling.domain.recurrence import Frequency, RecurrenceRule, WeeklySlot
from tutorflow.modules.scheduling.domain.series import LessonSeries, SeriesPause, SeriesSegment
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_snapshots import (
    LessonSnapshot,
    lesson_from_snapshot,
    lesson_snapshot,
)


class WeeklySlotSnapshot(TypedDict):
    weekday: int
    starts_at: str
    duration_minutes: int


class RuleSnapshot(TypedDict):
    first_date: str
    starts_at: str
    timezone: str
    frequency: str
    interval: int
    weekly_slots: list[WeeklySlotSnapshot]
    until: str | None
    count: int | None
    duration_minutes: int
    ambiguous_time: Literal["earlier", "later"] | None
    nonexistent_time: Literal["skip"] | None


class PauseSnapshot(TypedDict):
    id: str
    starts_at: str
    ends_at: str | None


class SegmentSnapshot(TypedDict):
    id: str
    rule: RuleSnapshot
    template: LessonSnapshot
    effective_at: str
    until_at: str | None


class SeriesSnapshot(TypedDict):
    schema: int
    id: str
    teacher_id: str
    created_at: str
    version: int
    deleted: bool
    pauses: list[PauseSnapshot]
    segments: list[SegmentSnapshot]


def rule_snapshot(rule: RecurrenceRule) -> RuleSnapshot:
    return {
        "first_date": rule.first_date.isoformat(),
        "starts_at": rule.starts_at.isoformat(),
        "timezone": rule.timezone,
        "frequency": rule.frequency,
        "interval": rule.interval,
        "weekly_slots": [
            {
                "weekday": slot.weekday,
                "starts_at": slot.starts_at.isoformat(),
                "duration_minutes": slot.duration_minutes,
            }
            for slot in rule.weekly_slots
        ],
        "until": rule.until.isoformat() if rule.until else None,
        "count": rule.count,
        "duration_minutes": rule.duration_minutes,
        "ambiguous_time": rule.ambiguous_time,
        "nonexistent_time": rule.nonexistent_time,
    }


def rule_from_snapshot(value: RuleSnapshot) -> RecurrenceRule:
    return RecurrenceRule(
        date.fromisoformat(value["first_date"]),
        time.fromisoformat(value["starts_at"]),
        value["timezone"],
        Frequency(value["frequency"]),
        value["interval"],
        tuple(
            WeeklySlot(
                slot["weekday"], time.fromisoformat(slot["starts_at"]), slot["duration_minutes"]
            )
            for slot in value["weekly_slots"]
        ),
        date.fromisoformat(value["until"]) if value["until"] else None,
        value["count"],
        value["duration_minutes"],
        value["ambiguous_time"],
        value["nonexistent_time"],
    )


def series_snapshot(series: LessonSeries) -> SeriesSnapshot:
    return {
        "schema": 1,
        "id": str(series.id),
        "teacher_id": str(series.teacher_id),
        "created_at": series.created_at.isoformat(),
        "version": series.version,
        "deleted": series.deleted,
        "pauses": [
            {
                "id": str(pause.id),
                "starts_at": pause.starts_at.isoformat(),
                "ends_at": pause.ends_at.isoformat() if pause.ends_at else None,
            }
            for pause in series.pauses
        ],
        "segments": [
            {
                "id": str(segment.id),
                "rule": rule_snapshot(segment.rule),
                "template": lesson_snapshot(segment.template),
                "effective_at": segment.effective_at.isoformat(),
                "until_at": segment.until_at.isoformat() if segment.until_at else None,
            }
            for segment in series.segments
        ],
    }


def series_from_snapshot(value: SeriesSnapshot) -> LessonSeries:
    if value["schema"] != 1:
        raise ValueError("Неизвестная версия снимка серии")

    return LessonSeries(
        UUID(value["id"]),
        UUID(value["teacher_id"]),
        datetime.fromisoformat(value["created_at"]),
        tuple(
            SeriesSegment(
                UUID(item["id"]),
                rule_from_snapshot(item["rule"]),
                lesson_from_snapshot(item["template"]),
                datetime.fromisoformat(item["effective_at"]),
                datetime.fromisoformat(item["until_at"]) if item["until_at"] else None,
            )
            for item in value["segments"]
        ),
        tuple(
            SeriesPause(
                UUID(item["id"]),
                datetime.fromisoformat(item["starts_at"]),
                datetime.fromisoformat(item["ends_at"]) if item["ends_at"] else None,
            )
            for item in value["pauses"]
        ),
        value["version"],
        value["deleted"],
    )
