"""Хранилище конструктора тестов и совместное использование банка."""

from contextlib import AbstractAsyncContextManager
from typing import Protocol
from uuid import UUID

from tutorflow.modules.assignments.application.contracts import Download
from tutorflow.modules.assignments.application.ports import AssignmentsRepository
from tutorflow.modules.assignments.domain.tests import BankQuestion, InteractiveTest


class TestsRepository(AssignmentsRepository, Protocol):
    async def find_question(
        self, teacher_id: UUID, question_id: UUID, *, lock: bool = False
    ) -> BankQuestion | None: ...

    async def list_questions(
        self,
        teacher_id: UUID,
        after_id: UUID | None,
        limit: int,
        query: str | None,
        tag: str | None,
        collection_id: UUID | None,
    ) -> list[BankQuestion]: ...

    async def save_question(self, question: BankQuestion) -> None: ...

    async def delete_question(self, teacher_id: UUID, question_id: UUID) -> None: ...

    async def find_test(
        self, teacher_id: UUID, test_id: UUID, *, lock: bool = False
    ) -> InteractiveTest | None: ...

    async def list_tests(
        self, teacher_id: UUID, after_id: UUID | None, limit: int, query: str | None = None
    ) -> list[InteractiveTest]: ...

    async def save_test(self, test: InteractiveTest) -> None: ...

    async def delete_test(self, teacher_id: UUID, test_id: UUID) -> None: ...

    async def find_test_download(
        self, teacher_id: UUID, test_id: UUID, file_id: UUID
    ) -> Download | None: ...

    async def find_question_download(
        self, teacher_id: UUID, question_id: UUID, file_id: UUID
    ) -> Download | None: ...


class TestsUnitOfWork(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[TestsRepository]: ...
