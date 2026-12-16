"""Устойчивые идентификаторы и значимые изменения расписания."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from tutorflow.modules.notifications.service import NotificationKind, feed, lesson_change


def test_reschedule_uses_new_time_and_deduplicates_a_group_event():
    now = datetime(2030, 1, 15, 8, tzinfo=UTC)
    changes = [
        lesson_change(
            revision_id=UUID(int=1),
            lesson_id=UUID(int=2),
            card_id=UUID(int=card),
            happened_at=now,
            title="Алгебра",
            previous_start=now.replace(hour=10),
            starts_at=now.replace(hour=13),
            was_cancelled=False,
            cancelled=False,
        )
        for card in (3, 4)
    ]
    items = feed([item for item in changes if item is not None])

    assert [(item.kind, item.starts_at) for item in items] == [
        (NotificationKind.LESSON_RESCHEDULED, now.replace(hour=13))
    ]


@pytest.mark.parametrize(
    ("was_cancelled", "cancelled", "expected"),
    [(False, False, None), (True, True, None), (False, True, NotificationKind.LESSON_CANCELLED)],
)
def test_only_new_cancellation_creates_an_event(
    was_cancelled: bool, cancelled: bool, expected: NotificationKind | None
):
    now = datetime(2030, 1, 15, 8, tzinfo=UTC)
    change = lesson_change(
        revision_id=UUID(int=1),
        lesson_id=UUID(int=2),
        card_id=None,
        happened_at=now,
        title="Алгебра",
        previous_start=now,
        starts_at=now,
        was_cancelled=was_cancelled,
        cancelled=cancelled,
    )

    assert (change.kind if change else None) is expected
