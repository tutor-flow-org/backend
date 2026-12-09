"""Порты назначения, учебной истории и совместной транзакции модулей."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from tutorflow.modules.assignments.application.contracts import Download
from tutorflow.modules.assignments.application.test_ports import TestsRepository
from tutorflow.modules.assignments.domain.work import Work, WorkItem
from tutorflow.modules.groups.public import LessonGroups
from tutorflow.modules.scheduling.public import AssignmentLessons
from tutorflow.modules.students.public import CardAccess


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
