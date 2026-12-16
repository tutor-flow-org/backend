"""Совместимость сохраняемой истории занятий до и после типизации."""

import json
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from tutorflow.modules.scheduling.domain.completion import Attendance, LessonOutcome
from tutorflow.modules.scheduling.domain.lessons import (
    Lesson,
    LessonConditions,
    LessonParticipant,
    ReplyState,
)
from tutorflow.modules.scheduling.domain.values import LessonPrice
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_snapshots import (
    lesson_from_snapshot,
    lesson_snapshot,
)


def test_lesson_snapshot_preserves_stored_json_and_reads_legacy_defaults():
    now = datetime(2030, 1, 1, 12, tzinfo=UTC)
    participant = LessonParticipant(
        uuid4(),
        "Ученик",
        LessonPrice(Decimal("125.50")),
        profile_id=uuid4(),
        profile_subject="Математика",
        state=ReplyState.ACCEPTED,
        deadline=now,
        response_by=uuid4(),
        replied_at=now,
        attendance=Attendance.PRESENT,
    )
    lesson = Lesson(
        uuid4(),
        uuid4(),
        LessonConditions(now, "UTC", 60, "Урок", "Математика", "online", "Заметка"),
        (participant,),
        group_id=uuid4(),
        group_name="Группа",
        confirmation=True,
        version=3,
        series_id=uuid4(),
        original_date=date(2030, 1, 1),
        outcome=LessonOutcome.HELD,
        completion_notes="Проведено",
        meeting_url="https://meet.example.org/lesson",
    )


    def old_json_value(value):
        if isinstance(value, date):
            return value.isoformat()

        return str(value)


    historical = json.loads(json.dumps(asdict(lesson), default=old_json_value))

    assert lesson_snapshot(lesson) == historical
    assert lesson_from_snapshot(historical) == lesson

    for key in (
        "series_id",
        "original_date",
        "cancelled",
        "cancellation_reason",
        "outcome",
        "completion_notes",
        "meeting_url",
    ):
        del historical[key]

    for key in ("cancelled", "cancellation_reason", "attendance"):
        del historical["participants"][0][key]

    assert lesson_from_snapshot(historical) == replace(
        lesson,
        series_id=None,
        original_date=None,
        outcome=LessonOutcome.UNRECORDED,
        completion_notes=None,
        meeting_url=None,
        participants=(replace(participant, attendance=Attendance.UNMARKED),),
    )
