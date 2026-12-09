"""Команды конструктора и снимки учебных вопросов."""

from dataclasses import dataclass
from uuid import UUID

from tutorflow.modules.assignments.domain.tests import AnswerType, InteractiveTest, QuestionSpec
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
            StudentQuestion(item.id, item.spec.content, item.spec.answer_type, item.spec.options)
            for item in test.items
        ),
        test.time_limit_seconds,
        test.shuffle,
    )
