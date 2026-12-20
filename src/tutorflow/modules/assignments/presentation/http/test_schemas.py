"""Команды и раздельные преподавательские и ученические проекции тестов."""

from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from tutorflow.modules.assignments.application.test_contracts import (
    QuestionDraft,
    TestDraft,
    TestItemDraft,
    student_preview,
)
from tutorflow.modules.assignments.domain.tests import (
    MAX_OPTION_LENGTH,
    MAX_OPTIONS,
    MAX_POINTS,
    MAX_QUESTIONS,
    MAX_TIME_LIMIT_SECONDS,
    AnswerType,
    BankQuestion,
    InteractiveTest,
    QuestionSpec,
)
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.presentation.http.schemas import (
    Collections,
    Description,
    Files,
    Links,
    Tags,
    Text,
    Title,
)


Points = Annotated[int, Field(strict=True, ge=0, le=MAX_POINTS)]
Options = Annotated[
    tuple[Annotated[str, Field(max_length=MAX_OPTION_LENGTH)], ...], Field(max_length=MAX_OPTIONS)
]
Indices = Annotated[
    tuple[Annotated[int, Field(strict=True, ge=0)], ...], Field(max_length=MAX_OPTIONS)
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuestionSpecInput(Input):
    text: Text = ""
    links: Links = ()
    file_ids: Files = ()
    answer_type: AnswerType = AnswerType.FREE
    options: Options = ()
    correct_indices: Indices = ()
    points: Points = 1
    private_note: Description | None = None
    explanation: Description | None = None
    source: Description | None = None
    topic: Description | None = None
    criteria: Description | None = None
    answer_key: Description | None = None

    def to_spec(self) -> QuestionSpec:
        content = (
            MaterialContent(self.text, self.links, self.file_ids)
            if self.text.strip() or self.links or self.file_ids
            else None
        )

        return QuestionSpec(
            content,
            self.answer_type,
            self.options,
            self.correct_indices,
            self.points,
            self.private_note,
            self.explanation,
            self.source,
            self.topic,
            self.criteria,
            self.answer_key,
        )


class BankMetadata(Input):
    title: Title | None = None
    tags: Tags = ()
    collection_ids: Collections = ()


class QuestionInput(QuestionSpecInput, BankMetadata):
    def to_draft(self) -> QuestionDraft:
        return QuestionDraft(
            self.to_spec(),
            self.title,
            self.tags,
            self.collection_ids,
        )


class ItemInput(Input):
    question_id: UUID | None = None
    item_id: UUID | None = None
    question: QuestionSpecInput | None = None
    points: Points | None = None

    def to_draft(self) -> TestItemDraft:
        return TestItemDraft(
            self.question_id,
            self.item_id,
            self.question.to_spec() if self.question is not None else None,
            self.points,
        )


class TestInput(Input):
    title: Title | None = None
    items: Annotated[tuple[ItemInput, ...], Field(max_length=MAX_QUESTIONS)] = ()
    time_limit_seconds: (
        Annotated[int, Field(strict=True, ge=1, le=MAX_TIME_LIMIT_SECONDS)] | None
    ) = None
    shuffle: bool = False

    def to_draft(self) -> TestDraft:
        return TestDraft(
            self.title,
            tuple(item.to_draft() for item in self.items),
            self.time_limit_seconds,
            self.shuffle,
        )


class QuestionPreview(BaseModel):
    exam_number: int | None = None
    id: UUID
    text: str
    links: tuple[str, ...]
    file_ids: tuple[UUID, ...]
    answer_type: AnswerType
    options: tuple[str, ...]

    @classmethod
    def from_spec(cls, item_id: UUID, spec: QuestionSpec) -> Self:
        content = spec.content

        return cls(
            id=item_id,
            exam_number=spec.exam_number,
            text=content.text if content else "",
            links=content.links if content else (),
            file_ids=content.file_ids if content else (),
            answer_type=spec.answer_type,
            options=spec.options,
        )


class QuestionView(QuestionPreview):
    correct_indices: tuple[int, ...]
    points: int
    private_note: str | None
    explanation: str | None
    source: str | None
    topic: str | None
    criteria: str | None
    answer_key: str | None
    ready: bool

    @classmethod
    def from_spec(cls, item_id: UUID, spec: QuestionSpec) -> Self:
        return cls(
            **QuestionPreview.from_spec(item_id, spec).model_dump(),
            correct_indices=spec.correct_indices,
            points=spec.points,
            private_note=spec.private_note,
            explanation=spec.explanation,
            source=spec.source,
            topic=spec.topic,
            criteria=spec.criteria,
            answer_key=spec.answer_key,
            ready=spec.ready,
        )


class BankQuestionView(QuestionView):
    title: str
    tags: tuple[str, ...]
    collection_ids: tuple[UUID, ...]

    @classmethod
    def from_question(cls, question: BankQuestion) -> Self:
        return cls(
            **QuestionView.from_spec(question.id, question.spec).model_dump(),
            title=question.title,
            tags=question.tags,
            collection_ids=question.collection_ids,
        )


class TestPreview(BaseModel):
    id: UUID
    title: str
    items: tuple[QuestionPreview, ...]
    time_limit_seconds: int | None
    shuffle: bool

    @classmethod
    def from_test(cls, test: InteractiveTest) -> Self:
        preview = student_preview(test)

        return cls(
            id=preview.id,
            title=preview.title,
            items=tuple(
                QuestionPreview(
                    id=item.id,
                    exam_number=item.exam_number,
                    text=item.content.text if item.content else "",
                    links=item.content.links if item.content else (),
                    file_ids=item.content.file_ids if item.content else (),
                    answer_type=item.answer_type,
                    options=item.options,
                )
                for item in preview.items
            ),
            time_limit_seconds=preview.time_limit_seconds,
            shuffle=preview.shuffle,
        )


class TestView(BaseModel):
    id: UUID
    content_version: str
    title: str
    items: tuple[QuestionView, ...]
    time_limit_seconds: int | None
    shuffle: bool
    ready: bool

    @classmethod
    def from_test(cls, test: InteractiveTest) -> Self:
        return cls(
            id=test.id,
            content_version=test.content_version,
            title=test.title,
            items=tuple(QuestionView.from_spec(item.id, item.spec) for item in test.items),
            time_limit_seconds=test.time_limit_seconds,
            shuffle=test.shuffle,
            ready=test.ready,
        )
