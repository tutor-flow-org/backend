"""Индивидуальные назначения и неизменяемые снимки учебного содержания."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

from tutorflow.modules.assignments.domain.attempts import TestAttempt
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.reviews import TestReview
from tutorflow.modules.assignments.domain.tests import InteractiveTest
from tutorflow.modules.assignments.domain.values import (
    DESCRIPTION_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    MaterialContent,
    clean_text,
    unique_ids,
)


MAX_WORK_RECIPIENTS = 100
MAX_WORK_ITEMS = 30
DEFAULT_WORK_TITLE = "Учебная работа"


def utc_time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise AssignmentError("invalid_work")

    return value.astimezone(UTC)


@dataclass(frozen=True)
class MaterialSnapshot:
    title: str
    description: str | None
    content: MaterialContent

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", clean_text(self.title, TITLE_MAX_LENGTH, required=True))

        if self.description is not None:
            object.__setattr__(
                self, "description", clean_text(self.description, DESCRIPTION_MAX_LENGTH) or None
            )

    @property
    def file_ids(self) -> tuple[UUID, ...]:
        return self.content.file_ids


@dataclass(frozen=True)
class WorkItem:
    id: UUID
    snapshot: MaterialSnapshot | InteractiveTest
    started_at: datetime | None = None
    attempt: TestAttempt | None = None
    review: TestReview | None = None
    paper: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.snapshot, InteractiveTest):
            self.snapshot.require_ready()

        if self.started_at is not None:
            object.__setattr__(self, "started_at", utc_time(self.started_at))

    @property
    def file_ids(self) -> tuple[UUID, ...]:
        return self.snapshot.file_ids

    def corrected(self, snapshot: MaterialSnapshot | InteractiveTest) -> WorkItem:
        if self.started_at is not None:
            return self

        return replace(
            self, snapshot=snapshot, paper=self.paper and isinstance(snapshot, InteractiveTest)
        )


@dataclass(frozen=True)
class Work:
    id: UUID
    batch_id: UUID
    teacher_id: UUID
    card_id: UUID
    lesson_id: UUID | None
    title: str
    created_at: datetime
    opens_at: datetime
    due_at: datetime | None
    allow_late: bool
    items: tuple[WorkItem, ...]
    cancelled_at: datetime | None = None
    subject: str | None = None
    library_only: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", clean_text(self.title, TITLE_MAX_LENGTH, required=True))
        object.__setattr__(self, "created_at", utc_time(self.created_at))
        object.__setattr__(self, "opens_at", utc_time(self.opens_at))

        if self.due_at is not None:
            due = utc_time(self.due_at)

            if due < self.opens_at:
                raise AssignmentError("invalid_work")

            object.__setattr__(self, "due_at", due)

        if self.cancelled_at is not None:
            object.__setattr__(self, "cancelled_at", utc_time(self.cancelled_at))

        if not self.items or len(self.items) > MAX_WORK_ITEMS:
            raise AssignmentError("invalid_work")

        if self.subject is not None:
            object.__setattr__(self, "subject", clean_text(self.subject, 4000) or None)

        if self.library_only and (
            self.due_at is not None
            or any(isinstance(i.snapshot, InteractiveTest) for i in self.items)
        ):
            raise AssignmentError("invalid_work")

        unique_ids(tuple(item.id for item in self.items), MAX_WORK_ITEMS)

    @property
    def started(self) -> bool:
        return any(item.started_at is not None for item in self.items)

    def is_open(self, now: datetime) -> bool:
        return utc_time(now) >= self.opens_at

    def require_editable(self) -> None:
        if self.cancelled_at is not None:
            raise AssignmentError("work_cancelled")

    def get_item(self, item_id: UUID) -> WorkItem:
        for item in self.items:
            if item.id == item_id:
                return item

        raise AssignmentError("work_item_not_found")

    def with_deadline(self, due_at: datetime | None, allow_late: bool | None) -> Work:
        self.require_editable()

        return replace(
            self, due_at=due_at, allow_late=self.allow_late if allow_late is None else allow_late
        )
