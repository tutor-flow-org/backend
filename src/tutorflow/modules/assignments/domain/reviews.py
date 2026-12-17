"""Проверка сданного теста и опубликованный снимок оценки."""

from dataclasses import dataclass, field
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
    comments: dict[UUID, str] = field(default_factory=dict[UUID, str])
    topics: dict[UUID, str] = field(default_factory=dict[UUID, str])


@dataclass(frozen=True)
class TestReview:
    manual_points: dict[UUID, int]
    comment: str | None
    revision: int
    published: PublishedReview | None = None
    comments: dict[UUID, str] = field(default_factory=dict[UUID, str])
    topics: dict[UUID, str] = field(default_factory=dict[UUID, str])


def review_test(
    test: InteractiveTest,
    attempt: TestAttempt,
    previous: TestReview | None,
    expected_revision: int,
    manual_points: dict[UUID, int],
    comment: str | None,
    publish_at: datetime | None,
    comments: dict[UUID, str] | None = None,
    topics: dict[UUID, str] | None = None,
    paper: bool = False,
) -> TestReview:
    if expected_revision != (previous.revision if previous else 0):
        raise AssignmentError("work_conflict")

    automatic = attempt.automatic_points(test)

    automatic.update({item.id: 0 for item in test.items if item.id not in attempt.answers})

    if paper:
        automatic = {}

    maximum = {item.id: item.spec.points for item in test.items}
    required = maximum.keys() - automatic.keys()


    def feedback(values: dict[UUID, str] | None) -> dict[UUID, str]:
        if not values:
            return {}

        if not values.keys() <= maximum.keys():
            raise AssignmentError("invalid_work_review")

        return {
            key: clean_text(value, DESCRIPTION_MAX_LENGTH)
            for key, value in values.items()
            if value.strip()
        }


    comments = feedback(comments)
    topics = feedback(topics)

    if any(
        key not in maximum or not 0 <= points <= maximum[key]
        for key, points in manual_points.items()
    ):
        raise AssignmentError("invalid_work_review")

    if publish_at is not None and not required <= manual_points.keys():
        raise AssignmentError("work_review_incomplete")

    comment = (clean_text(comment, DESCRIPTION_MAX_LENGTH) or None) if comment is not None else None
    revision = expected_revision + 1
    published = previous.published if previous else None

    if publish_at is not None:
        published = PublishedReview(
            automatic | manual_points, comment, publish_at, revision, comments, topics
        )

    return TestReview(manual_points, comment, revision, published, comments, topics)
