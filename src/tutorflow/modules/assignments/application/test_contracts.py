"""Контракты и порты конструктора тестов."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from tutorflow.modules.assignments.application.contracts import AssignmentsRepository, Download
from tutorflow.modules.assignments.domain.tests import (
    AnswerType,
    BankQuestion,
    InteractiveTest,
    QuestionSpec,
)
from tutorflow.modules.assignments.domain.values import MaterialContent


@dataclass(frozen=True)
class QuestionDraft:
    spec: QuestionSpec
    title: str | None = None
    tags: tuple[str, ...] = ()
    collection_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class TestItemDraft:
    question_id: UUID | None = None
    item_id: UUID | None = None
    question: QuestionSpec | None = None
    points: int | None = None


@dataclass(frozen=True)
class TestDraft:
    title: str | None = None
    items: tuple[TestItemDraft, ...] = ()
    time_limit_seconds: int | None = None
    shuffle: bool = False


@dataclass(frozen=True)
class StudentQuestion:
    id: UUID
    exam_number: int | None
    content: MaterialContent | None
    answer_type: AnswerType
    options: tuple[str, ...]


@dataclass(frozen=True)
class StudentTest:
    id: UUID
    title: str
    items: tuple[StudentQuestion, ...]
    time_limit_seconds: int | None
    shuffle: bool


def student_preview(test: InteractiveTest) -> StudentTest:
    return StudentTest(
        test.id,
        test.title,
        tuple(
            StudentQuestion(
                item.id,
                item.spec.exam_number,
                item.spec.content,
                item.spec.answer_type,
                item.spec.options,
            )
            for item in test.items
        ),
        test.time_limit_seconds,
        test.shuffle,
    )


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
