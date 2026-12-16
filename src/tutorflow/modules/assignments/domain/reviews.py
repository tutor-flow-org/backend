"""Проверка сданного теста и опубликованный снимок оценки."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from .attempts import TestAttempt
from .exceptions import AssignmentError
from .tests import InteractiveTest
from .values import DESCRIPTION_MAX_LENGTH, clean_text


@dataclass(frozen=True)
class PublishedReview:
    points: dict[UUID, int]
    comment: str | None
    published_at: datetime
    revision: int


@dataclass(frozen=True)
class TestReview:
    manual_points: dict[UUID, int]
    comment: str | None
    revision: int
    published: PublishedReview | None = None


def review_test(
    test: InteractiveTest,
    attempt: TestAttempt,
    previous: TestReview | None,
    expected_revision: int,
    manual_points: dict[UUID, int],
    comment: str | None,
    publish_at: datetime | None,
) -> TestReview:
    if expected_revision != (previous.revision if previous else 0):
        raise AssignmentError("work_conflict")

    automatic = attempt.automatic_points(test)

    automatic.update({item.id: 0 for item in test.items if item.id not in attempt.answers})

    required = {item.id: item.spec.points for item in test.items if item.id not in automatic}

    if any(
        key not in required or not 0 <= points <= required[key]
        for key, points in manual_points.items()
    ):
        raise AssignmentError("invalid_work_review")

    if publish_at is not None and manual_points.keys() != required.keys():
        raise AssignmentError("work_review_incomplete")

    comment = (clean_text(comment, DESCRIPTION_MAX_LENGTH) or None) if comment is not None else None
    revision = expected_revision + 1
    published = previous.published if previous else None

    if publish_at is not None:
        published = PublishedReview(automatic | manual_points, comment, publish_at, revision)

    return TestReview(manual_points, comment, revision, published)
