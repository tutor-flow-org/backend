"""Раздельные HTTP-проекции выданной работы и закрытого содержимого преподавателя."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from tutorflow.modules.assignments.application.contracts import AssignmentDraft
from tutorflow.modules.assignments.application.work_contracts import (
    AssignmentSource,
    AttemptProgress,
    HistorySource,
    InlineMaterialSource,
    TestSource,
    WorkDetail,
    WorkDraft,
    WorkSource,
)
from tutorflow.modules.assignments.domain.attempts import TestAnswer
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.tests import MAX_OPTIONS, InteractiveTest
from tutorflow.modules.assignments.domain.values import DESCRIPTION_MAX_LENGTH
from tutorflow.modules.assignments.domain.work import (
    MAX_WORK_ITEMS,
    MAX_WORK_RECIPIENTS,
    MaterialSnapshot,
    Work,
    WorkItem,
)
from tutorflow.modules.assignments.presentation.http.schemas import (
    Description,
    Files,
    FileView,
    Links,
    Text,
    Title,
)
from tutorflow.modules.assignments.presentation.http.test_schemas import TestPreview, TestView


CardIds = Annotated[tuple[UUID, ...], Field(max_length=MAX_WORK_RECIPIENTS)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InlineMaterial(Input):
    title: Title | None = None
    description: Description | None = None
    text: Text = ""
    links: Links = ()
    file_ids: Files = ()

    def to_draft(self) -> AssignmentDraft:
        return AssignmentDraft(self.title, self.description, self.text, self.links, self.file_ids)


class SourceInput(Input):
    assignment_id: UUID | None = None
    test_id: UUID | None = None
    material: InlineMaterial | None = None
    history_work_id: UUID | None = None
    history_item_id: UUID | None = None
    save_to_bank: bool = False

    def to_source(self) -> WorkSource:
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

        if self.assignment_id is not None:
            return AssignmentSource(self.assignment_id)

        if self.test_id is not None:
            return TestSource(self.test_id)

        if self.material is not None:
            return InlineMaterialSource(self.material.to_draft(), self.save_to_bank)

        if self.history_work_id is not None and self.history_item_id is not None:
            return HistorySource(self.history_work_id, self.history_item_id, self.save_to_bank)

        raise AssignmentError("invalid_work")


class WorkInput(Input):
    items: Annotated[tuple[SourceInput, ...], Field(min_length=1, max_length=MAX_WORK_ITEMS)]
    card_ids: CardIds = ()
    group_ids: CardIds = ()
    lesson_id: UUID | None = None
    include_lesson_participants: bool = True
    exclude_card_ids: CardIds = ()
    title: Title | None = None
    opens_at: datetime | None = None
    due_at: datetime | None = None
    allow_late: bool = True

    def to_draft(self) -> WorkDraft:
        return WorkDraft(
            tuple(item.to_source() for item in self.items),
            self.card_ids,
            self.group_ids,
            self.lesson_id,
            self.include_lesson_participants,
            self.exclude_card_ids,
            self.title,
            self.opens_at,
            self.due_at,
            self.allow_late,
        )


class Targets(Input):
    card_ids: CardIds | None = None


class DeadlineInput(Targets):
    due_at: datetime | None
    allow_late: bool | None = None


class CorrectionInput(Targets):
    source: SourceInput


class MaterialView(BaseModel):
    title: str
    description: str | None
    text: str
    links: tuple[str, ...]
    file_ids: tuple[UUID, ...]

    @classmethod
    def from_snapshot(cls, snapshot: MaterialSnapshot) -> Self:
        return cls(
            title=snapshot.title,
            description=snapshot.description,
            text=snapshot.content.text,
            links=snapshot.content.links,
            file_ids=snapshot.file_ids,
        )


class TestAttemptRevision(Input):
    revision: Annotated[int, Field(ge=1)]


class TestAnswerInput(TestAttemptRevision):
    answer: (
        Annotated[str, Field(max_length=DESCRIPTION_MAX_LENGTH)]
        | Annotated[tuple[StrictInt, ...], Field(max_length=MAX_OPTIONS)]
        | None
    )


class TestAttemptView(BaseModel):
    revision: int
    question_order: tuple[UUID, ...]
    answers: dict[UUID, TestAnswer]
    expires_at: datetime | None
    submitted_at: datetime | None
    observed_at: datetime

    @classmethod
    def from_progress(cls, progress: AttemptProgress) -> Self:
        attempt = progress.item.attempt

        assert attempt is not None

        return cls(
            revision=attempt.revision,
            question_order=attempt.question_order,
            answers=attempt.answers,
            expires_at=attempt.expires_at,
            submitted_at=progress.effective_submission,
            observed_at=progress.observed_at,
        )


class TestSubmission(BaseModel):
    submitted_at: datetime
    answers: dict[UUID, TestAnswer]
    automatic_points: dict[UUID, int]

    @classmethod
    def from_item(cls, item: WorkItem, detail: WorkDetail) -> Self | None:
        attempt = item.attempt
        test = item.snapshot

        if attempt is None or not isinstance(test, InteractiveTest):
            return None

        submitted_at = attempt.submission_time(detail.observed_at, detail.work.cancelled_at)

        if submitted_at is None:
            return None

        points: dict[UUID, int] = {}

        for question in test.items:
            answer = attempt.answers.get(question.id)
            score = question.spec.automatic_points(answer if isinstance(answer, tuple) else ())

            if score is not None:
                points[question.id] = score

        return cls(submitted_at=submitted_at, answers=attempt.answers, automatic_points=points)


class TeacherItemView(BaseModel):
    id: UUID
    started_at: datetime | None
    material: MaterialView | None = None
    test: TestView | None = None
    submission: TestSubmission | None = None

    @classmethod
    def from_item(cls, item: WorkItem, detail: WorkDetail) -> Self:
        if isinstance(item.snapshot, InteractiveTest):
            return cls(
                id=item.id,
                started_at=item.started_at,
                test=TestView.from_test(item.snapshot),
                submission=TestSubmission.from_item(item, detail),
            )

        return cls(
            id=item.id,
            started_at=item.started_at,
            material=MaterialView.from_snapshot(item.snapshot),
        )


class StudentItemView(BaseModel):
    id: UUID
    started_at: datetime | None
    material: MaterialView | None = None
    test: TestPreview | None = None
    attempt: TestAttemptView | None = None
    attempt_available: bool = True

    @classmethod
    def from_item(cls, item: WorkItem, detail: WorkDetail) -> Self:
        if isinstance(item.snapshot, InteractiveTest):
            current = (
                item.attempt
                if item.attempt and item.attempt.student_id == detail.student_id
                else None
            )
            attempt = (
                TestAttemptView.from_progress(
                    AttemptProgress(
                        item,
                        current.submission_time(detail.observed_at, detail.work.cancelled_at),
                        detail.observed_at,
                    )
                )
                if current is not None
                else None
            )

            return cls(
                id=item.id,
                started_at=item.started_at if current else None,
                test=TestPreview.from_test(item.snapshot),
                attempt=attempt,
                attempt_available=item.attempt is None or current is not None,
            )

        return cls(
            id=item.id,
            started_at=item.started_at,
            material=MaterialView.from_snapshot(item.snapshot),
        )


class WorkSummary(BaseModel):
    id: UUID
    card_id: UUID
    lesson_id: UUID | None
    title: str
    created_at: datetime
    opens_at: datetime
    due_at: datetime | None
    allow_late: bool
    cancelled_at: datetime | None

    @classmethod
    def from_work(cls, work: Work) -> Self:
        return cls(
            id=work.id,
            card_id=work.card_id,
            lesson_id=work.lesson_id,
            title=work.title,
            created_at=work.created_at,
            opens_at=work.opens_at,
            due_at=work.due_at,
            allow_late=work.allow_late,
            cancelled_at=work.cancelled_at,
        )


class TeacherWorkSummary(WorkSummary):
    batch_id: UUID

    @classmethod
    def from_work(cls, work: Work) -> Self:
        return cls(**WorkSummary.from_work(work).model_dump(), batch_id=work.batch_id)


class TeacherWorkDetail(TeacherWorkSummary):
    archived: bool
    items: tuple[TeacherItemView, ...]
    files: tuple[FileView, ...]

    @classmethod
    def from_detail(cls, detail: WorkDetail) -> Self:
        return cls(
            **TeacherWorkSummary.from_work(detail.work).model_dump(),
            archived=detail.archived,
            items=tuple(TeacherItemView.from_item(item, detail) for item in detail.work.items),
            files=tuple(FileView.from_file(file) for file in detail.files),
        )


class StudentWorkSummary(WorkSummary):
    archived: bool
    content_visible: bool

    @classmethod
    def from_detail(cls, detail: WorkDetail) -> Self:
        return cls(
            **WorkSummary.from_work(detail.work).model_dump(),
            archived=detail.archived,
            content_visible=detail.content_visible,
        )


class StudentWorkDetail(StudentWorkSummary):
    items: tuple[StudentItemView, ...] | None
    files: tuple[FileView, ...]

    @classmethod
    def from_detail(cls, detail: WorkDetail) -> Self:
        return cls(
            **StudentWorkSummary.from_detail(detail).model_dump(),
            items=tuple(StudentItemView.from_item(item, detail) for item in detail.work.items)
            if detail.content_visible
            else None,
            files=tuple(FileView.from_file(file) for file in detail.files),
        )


class WorkBatchView(BaseModel):
    batch_id: UUID
    works: list[TeacherWorkSummary]
    item_ids: tuple[UUID, ...]

    @classmethod
    def from_works(cls, works: list[Work]) -> Self:
        return cls(
            batch_id=works[0].batch_id,
            works=[TeacherWorkSummary.from_work(work) for work in works],
            item_ids=tuple(item.id for item in works[0].items),
        )


class LessonRecipientView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    card_id: UUID
    name: str
    eligible: bool


class WorkChangeView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    changed: tuple[UUID, ...]
    unchanged: tuple[UUID, ...]


class WorkCancelView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    deleted: tuple[UUID, ...]
    cancelled: tuple[UUID, ...]
    unchanged: tuple[UUID, ...]


class SavedMaterialView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    kind: str
    id: UUID
