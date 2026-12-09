"""Контракты и порты назначенных работ."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from tutorflow.modules.assignments.application.contracts import AssignmentDraft, Download
from tutorflow.modules.assignments.application.test_contracts import TestsRepository
from tutorflow.modules.assignments.domain.entities import MaterialFile
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.work import Work, WorkItem
from tutorflow.modules.groups import LessonGroups
from tutorflow.modules.scheduling.public import AssignmentLessons
from tutorflow.modules.students import CardAccess


@dataclass(frozen=True)
class WorkSource:
    assignment_id: UUID | None = None
    test_id: UUID | None = None
    material: AssignmentDraft | None = None
    history_work_id: UUID | None = None
    history_item_id: UUID | None = None
    save_to_bank: bool = False

    def __post_init__(self) -> None:
        history = self.history_work_id is not None

        if (
            history != (self.history_item_id is not None)
            or sum(
                (
                    self.assignment_id is not None,
                    self.test_id is not None,
                    self.material is not None,
                    history,
                )
            )
            != 1
            or self.save_to_bank
            and self.material is None
            and not history
        ):
            raise AssignmentError("invalid_work")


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
    files: tuple[MaterialFile, ...] = ()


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
    async def add_work(self, work: Work) -> None: ...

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

    async def batch_cards(self, teacher_id: UUID, batch_id: UUID) -> tuple[UUID, ...]: ...

    async def lock_batch(
        self, teacher_id: UUID, batch_id: UUID, card_ids: tuple[UUID, ...]
    ) -> list[Work]: ...

    async def save_work_deadline(self, work: Work) -> None: ...

    async def save_work_item(self, work: Work, item: WorkItem) -> None: ...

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
