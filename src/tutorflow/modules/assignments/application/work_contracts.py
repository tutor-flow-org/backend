"""Контракты и порты назначенных работ."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar, Protocol
from uuid import UUID

from tutorflow.modules.assignments.application.contracts import AssignmentDraft, Download
from tutorflow.modules.assignments.application.test_contracts import TestsRepository
from tutorflow.modules.assignments.domain.entities import MaterialFile
from tutorflow.modules.assignments.domain.work import Work, WorkItem
from tutorflow.modules.groups import LessonGroups
from tutorflow.modules.scheduling import AssignmentLessons
from tutorflow.modules.students import CardAccess


@dataclass(frozen=True)
class AssignmentSource:
    assignment_id: UUID
    save_to_bank: ClassVar[bool] = False


@dataclass(frozen=True)
class TestSource:
    test_id: UUID
    content_version: str | None = None
    paper: bool = False
    save_to_bank: ClassVar[bool] = False


@dataclass(frozen=True)
class InlineMaterialSource:
    material: AssignmentDraft
    save_to_bank: bool = False


@dataclass(frozen=True)
class HistorySource:
    work_id: UUID
    item_id: UUID
    save_to_bank: bool = False


type WorkSource = AssignmentSource | TestSource | InlineMaterialSource | HistorySource


@dataclass(frozen=True)
class WorkDraft:
    items: tuple[WorkSource, ...]
    card_ids: tuple[UUID, ...] = ()
    group_ids: tuple[UUID, ...] = ()
    lesson_id: UUID | None = None
    include_lesson_participants: bool = True
    exclude_card_ids: tuple[UUID, ...] = ()
    title: str | None = None
    opens_at: datetime | None = None
    due_at: datetime | None = None
    allow_late: bool = True
    subject: str | None = None
    library_only: bool = False


@dataclass(frozen=True)
class MaterialMark:
    opened: bool = False
    favorite: bool = False


@dataclass(frozen=True)
class LessonRecipient:
    card_id: UUID
    name: str
    eligible: bool


@dataclass(frozen=True)
class WorkDetail:
    work: Work
    archived: bool
    content_visible: bool
    observed_at: datetime
    student_id: UUID | None = None
    files: tuple[MaterialFile, ...] = ()
    marks: dict[UUID, MaterialMark] = field(default_factory=dict[UUID, MaterialMark])


@dataclass(frozen=True)
class AttemptProgress:
    item: WorkItem
    effective_submission: datetime | None
    observed_at: datetime


@dataclass(frozen=True)
class ReviewDraft:
    revision: int
    manual_points: dict[UUID, int]
    comment: str | None
    publish: bool
    comments: dict[UUID, str] = field(default_factory=dict[UUID, str])
    topics: dict[UUID, str] = field(default_factory=dict[UUID, str])


@dataclass(frozen=True)
class WorkChangeResult:
    changed: tuple[UUID, ...]
    unchanged: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class WorkCancelResult:
    deleted: tuple[UUID, ...]
    cancelled: tuple[UUID, ...]
    unchanged: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class SavedMaterial:
    kind: str
    id: UUID


class WorkRepository(TestsRepository, Protocol):
    async def material_marks(
        self, student_id: UUID, work_ids: list[UUID]
    ) -> dict[UUID, dict[UUID, MaterialMark]]: ...

    async def mark_material(
        self, student_id: UUID, work_id: UUID, item_id: UUID, opened: bool, favorite: bool | None
    ) -> None: ...

    async def save_pages(self, work: Work, item: WorkItem, pages: tuple[str, ...]) -> None: ...

    async def pages(self, work: Work, item: WorkItem) -> list[str]: ...

    async def add_works(self, works: list[Work]) -> None: ...

    async def find_work(
        self, teacher_id: UUID, work_id: UUID, *, lock: bool = False
    ) -> Work | None: ...

    async def find_history_item(
        self, teacher_id: UUID, work_id: UUID, item_id: UUID
    ) -> WorkItem | None: ...

    async def list_works(
        self,
        teacher_id: UUID,
        after_id: UUID | None,
        limit: int,
        card_id: UUID | None,
        lesson_id: UUID | None,
        batch_id: UUID | None,
    ) -> list[Work]: ...

    async def list_for_review(
        self, teacher_id: UUID, after_id: UUID | None, limit: int, now: datetime, pending: bool
    ) -> list[Work]: ...

    async def list_published_results(
        self, teacher_id: UUID, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[Work]: ...

    async def batch_cards(self, teacher_id: UUID, batch_id: UUID) -> tuple[UUID, ...]: ...

    async def lock_batch(
        self, teacher_id: UUID, batch_id: UUID, card_ids: tuple[UUID, ...]
    ) -> list[Work]: ...

    async def save_work_deadline(self, work: Work) -> None: ...

    async def save_work_item(self, work: Work, item: WorkItem) -> None: ...

    async def save_test_attempt(self, work: Work, item: WorkItem) -> None: ...

    async def save_test_review(self, work: Work, item: WorkItem) -> None: ...

    async def cancel_work(self, work: Work) -> None: ...

    async def delete_work(self, work: Work) -> None: ...

    async def find_work_download(
        self, teacher_id: UUID, work_id: UUID, item_id: UUID, file_id: UUID
    ) -> Download | None: ...


@dataclass(frozen=True)
class WorkTransaction:
    works: WorkRepository
    cards: CardAccess
    groups: LessonGroups
    lessons: AssignmentLessons


class WorkUnitOfWork(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[WorkTransaction]: ...
