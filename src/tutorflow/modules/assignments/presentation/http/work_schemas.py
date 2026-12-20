"""Раздельные HTTP-проекции выданной работы и закрытого содержимого преподавателя."""

import re
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from tutorflow.modules.assignments.application.contracts import AssignmentDraft
from tutorflow.modules.assignments.application.study import MAX_PAGES, PreparationMode
from tutorflow.modules.assignments.application.work_contracts import (
    AssignmentSource,
    AttemptProgress,
    HistorySource,
    InlineMaterialSource,
    ReviewDraft,
    TestSource,
    WorkDetail,
    WorkDraft,
    WorkSource,
)
from tutorflow.modules.assignments.domain.attempts import TestAnswer
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.tests import (
    MAX_OPTIONS,
    MAX_POINTS,
    MAX_QUESTIONS,
    InteractiveTest,
)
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
from tutorflow.modules.assignments.presentation.http.test_schemas import (
    QuestionSpecInput,
    TestPreview,
    TestView,
)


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
    paper: bool = False
    assignment_id: UUID | None = None
    test_id: UUID | None = None
    test_version: Annotated[str | None, Field(pattern="^[a-f0-9]{64}$")] = None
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
            or (self.test_version is not None or self.paper)
            and self.test_id is None
        ):
            raise AssignmentError("invalid_work")

        if self.assignment_id is not None:
            return AssignmentSource(self.assignment_id)

        if self.test_id is not None:
            return TestSource(self.test_id, self.test_version, self.paper)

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
    subject: Title | None = None
    library_only: bool = False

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
            self.subject,
            self.library_only,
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
    question_order: tuple[UUID, ...]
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

        return cls(
            submitted_at=submitted_at,
            question_order=attempt.question_order,
            answers=attempt.answers,
            automatic_points={} if item.paper else attempt.automatic_points(test),
        )


class PreparationInput(Input):
    mode: PreparationMode
    assignment_ids: Annotated[list[UUID], Field(max_length=8)]
    original: QuestionSpecInput | None = None


class PaperInput(Input):
    paper_version: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
    card_id: UUID
    work_id: UUID
    item_id: UUID
    pages: Annotated[tuple[str, ...], Field(min_length=1, max_length=MAX_PAGES)]


class TestReviewInput(Input):
    comments: dict[UUID, Description] = Field(
        default_factory=dict[UUID, str], max_length=MAX_QUESTIONS
    )
    topics: dict[UUID, Description] = Field(
        default_factory=dict[UUID, str], max_length=MAX_QUESTIONS
    )
    revision: Annotated[int, Field(ge=0)]
    manual_points: Annotated[
        dict[UUID, Annotated[StrictInt, Field(ge=0, le=MAX_POINTS)]],
        Field(max_length=MAX_QUESTIONS),
    ]
    comment: Description | None = None
    publish: bool = False

    def to_draft(self) -> ReviewDraft:
        return ReviewDraft(
            self.revision,
            self.manual_points,
            self.comment,
            self.publish,
            self.comments,
            self.topics,
        )


class PublishedScore(BaseModel):
    title: str
    points: int
    maximum_points: int
    comment: str | None
    published_at: datetime

    @classmethod
    def from_item(cls, item: WorkItem) -> Self | None:
        published = item.review.published if item.review else None
        test = item.snapshot

        if published is None or not isinstance(test, InteractiveTest):
            return None

        return cls(
            title=test.title,
            points=sum(published.points.values()),
            maximum_points=sum(question.spec.points for question in test.items),
            comment=published.comment,
            published_at=published.published_at,
        )


class PublishedAnswerKey(BaseModel):
    answer_key: str | None
    comment: str | None
    correct_indices: tuple[int, ...]
    explanation: str | None


class PublishedTestResult(PublishedScore):
    question_points: dict[UUID, int]
    keys: dict[UUID, PublishedAnswerKey]

    @classmethod
    def from_test_result(cls, item: WorkItem) -> Self | None:
        score = PublishedScore.from_item(item)
        review = item.review
        test = item.snapshot

        if (
            score is None
            or review is None
            or review.published is None
            or not isinstance(test, InteractiveTest)
        ):
            return None

        return cls(
            **score.model_dump(),
            question_points=review.published.points,
            keys={
                question.id: PublishedAnswerKey(
                    answer_key=question.spec.answer_key,
                    comment=review.published.comments.get(question.id),
                    correct_indices=question.spec.correct_indices,
                    explanation=question.spec.explanation,
                )
                for question in test.items
            },
        )


class TestReviewView(BaseModel):
    comments: dict[UUID, str]
    topics: dict[UUID, str]
    published_topics: dict[UUID, str]
    published_points: dict[UUID, int]
    revision: int
    manual_points: dict[UUID, int]
    comment: str | None
    published: PublishedScore | None
    has_unpublished_changes: bool

    @classmethod
    def from_item(cls, item: WorkItem) -> Self | None:
        review = item.review

        if review is None:
            return None

        return cls(
            revision=review.revision,
            comments=review.comments,
            topics=review.topics,
            published_topics=review.published.topics if review.published else {},
            published_points=review.published.points if review.published else {},
            manual_points=review.manual_points,
            comment=review.comment,
            published=PublishedScore.from_item(item),
            has_unpublished_changes=review.published is None
            or review.published.revision != review.revision,
        )


class TeacherItemView(BaseModel):
    paper: bool = False
    id: UUID
    started_at: datetime | None
    material: MaterialView | None = None
    test: TestView | None = None
    submission: TestSubmission | None = None
    review: TestReviewView | None = None

    @classmethod
    def from_item(cls, item: WorkItem, detail: WorkDetail) -> Self:
        if isinstance(item.snapshot, InteractiveTest):
            return cls(
                id=item.id,
                paper=item.paper,
                started_at=item.started_at,
                test=TestView.from_test(item.snapshot),
                submission=TestSubmission.from_item(item, detail),
                review=TestReviewView.from_item(item),
            )

        return cls(
            id=item.id,
            started_at=item.started_at,
            material=MaterialView.from_snapshot(item.snapshot),
        )


class StudentItemView(BaseModel):
    paper_version: str | None = None
    paper: bool = False
    id: UUID
    started_at: datetime | None
    material: MaterialView | None = None
    test: TestPreview | None = None
    attempt: TestAttemptView | None = None
    attempt_available: bool = True
    result: PublishedTestResult | None = None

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
                paper=item.paper,
                paper_version=item.snapshot.content_version if item.paper else None,
                started_at=item.started_at if current else None,
                test=TestPreview.from_test(item.snapshot),
                attempt=attempt,
                attempt_available=item.attempt is None or current is not None,
                result=PublishedTestResult.from_test_result(item) if current else None,
            )

        return cls(
            id=item.id,
            started_at=item.started_at,
            material=MaterialView.from_snapshot(item.snapshot),
        )


class WorkSummary(BaseModel):
    subject: str | None = None
    library_only: bool = False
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
            subject=work.subject,
            library_only=work.library_only,
            title=work.title,
            created_at=work.created_at,
            opens_at=work.opens_at,
            due_at=work.due_at,
            allow_late=work.allow_late,
            cancelled_at=work.cancelled_at,
        )


class QuestionProgress(BaseModel):
    id: UUID
    number: int
    topic: str
    points: int
    maximum: int


class TestProgress(BaseModel):
    paper: bool = False
    started: bool = False
    has_unpublished_changes: bool = False
    exam_codes: tuple[str, ...] = ()
    item_id: UUID
    title: str
    submitted_at: datetime | None
    published_at: datetime | None
    questions: list[QuestionProgress]
    points: int | None = None
    maximum_points: int | None = None

    @classmethod
    def from_item(
        cls, item: WorkItem, work: Work, now: datetime, *, include_questions: bool
    ) -> Self:
        test = item.snapshot

        assert isinstance(test, InteractiveTest)

        published = item.review.published if item.review else None
        ordered = test.items

        if include_questions and published and item.attempt:
            by_id = {q.id: q for q in test.items}
            ordered = tuple(by_id[key] for key in item.attempt.question_order)

        return cls(
            item_id=item.id,
            paper=item.paper,
            started=item.started_at is not None,
            has_unpublished_changes=item.review is not None
            and (published is None or published.revision != item.review.revision),
            exam_codes=tuple(
                q.spec.source.removeprefix("ФИПИ ЕГЭ · ")
                for q in ordered
                if include_questions
                and q.spec.source
                and re.fullmatch("ФИПИ ЕГЭ · [0-9A-F]{6}", q.spec.source)
            ),
            title=test.title,
            submitted_at=item.attempt.submission_time(now, work.cancelled_at)
            if item.attempt
            else None,
            published_at=published.published_at if published else None,
            points=sum(published.points.values()) if published else None,
            maximum_points=sum(q.spec.points for q in test.items) if published else None,
            questions=[
                QuestionProgress(
                    id=q.id,
                    number=i,
                    topic=published.topics.get(q.id) or q.spec.topic or "Без темы",
                    points=published.points[q.id],
                    maximum=q.spec.points,
                )
                for i, q in enumerate(ordered, 1)
            ]
            if published and include_questions
            else [],
        )


class TeacherWorkSummary(WorkSummary):
    progress: tuple[TestProgress, ...] = ()

    @classmethod
    def with_progress(cls, work: Work, now: datetime, *, include_questions: bool = True) -> Self:
        return cls(
            **WorkSummary.from_work(work).model_dump(),
            batch_id=work.batch_id,
            progress=tuple(
                TestProgress.from_item(item, work, now, include_questions=include_questions)
                for item in work.items
                if isinstance(item.snapshot, InteractiveTest)
            ),
        )

    batch_id: UUID

    @classmethod
    def from_work(cls, work: Work) -> Self:
        return cls(**WorkSummary.from_work(work).model_dump(), batch_id=work.batch_id)


class ReviewStatus(BaseModel):
    item_id: UUID
    title: str
    paper: bool
    submitted_at: datetime
    published: bool
    graded: int
    total: int
    points: int
    maximum: int
    automatic: int


class ReviewQueueWork(TeacherWorkSummary):
    teacher_id: UUID
    reviews: list[ReviewStatus]

    @classmethod
    def for_review(cls, work: Work, now: datetime, pending: bool) -> Self:
        rows: list[ReviewStatus] = []

        for item in work.items:
            test = item.snapshot
            attempt = item.attempt

            if not isinstance(test, InteractiveTest) or not attempt:
                continue

            submitted = attempt.submission_time(now, work.cancelled_at)
            review = item.review
            published = review.published if review else None
            current = bool(published and review and published.revision == review.revision)

            if not submitted or (pending and current):
                continue

            automatic = attempt.review_points(test, paper=item.paper)
            manual = review.manual_points if review else {}
            scores = automatic | manual

            if published and current:
                scores = published.points

            rows.append(
                ReviewStatus(
                    item_id=item.id,
                    title=test.title,
                    paper=item.paper,
                    submitted_at=submitted,
                    published=current,
                    graded=len(scores),
                    total=len(test.items),
                    points=sum(scores.values()),
                    maximum=sum(q.spec.points for q in test.items),
                    automatic=len(automatic.keys() - manual.keys()),
                )
            )

        return cls(
            **TeacherWorkSummary.from_work(work).model_dump(),
            teacher_id=work.teacher_id,
            reviews=rows,
        )


class AdultWorkResults(BaseModel):
    id: UUID
    title: str
    results: tuple[PublishedScore, ...]

    @classmethod
    def from_work(cls, work: Work) -> Self:
        return cls(
            id=work.id,
            title=work.title,
            results=tuple(
                score
                for item in work.items
                if (score := PublishedScore.from_item(item)) is not None
            ),
        )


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


class StudentNextTest(BaseModel):
    paper: bool = False
    item_id: UUID
    started: bool
    answered: int
    total: int


class StudentScore(PublishedScore):
    item_id: UUID


class MaterialMarkInput(Input):
    opened: bool = False
    favorite: bool | None = None


class StudentMaterialSummary(BaseModel):
    item_id: UUID
    title: str
    filename: str | None
    media_type: str | None
    has_links: bool
    opened: bool
    favorite: bool


def library_items(detail: WorkDetail) -> list[StudentMaterialSummary]:
    if not detail.content_visible or detail.work.cancelled_at is not None:
        return []

    files = {f.id: f for f in detail.files}
    result: list[StudentMaterialSummary] = []

    for item in detail.work.items:
        if not isinstance(item.snapshot, MaterialSnapshot):
            continue

        file = files.get(item.file_ids[0]) if item.file_ids else None
        mark = detail.marks.get(item.id)

        result.append(
            StudentMaterialSummary(
                item_id=item.id,
                title=item.snapshot.title,
                filename=file.filename if file else None,
                media_type=file.media_type if file else None,
                has_links=bool(item.snapshot.content.links),
                opened=mark.opened if mark else False,
                favorite=mark.favorite if mark else False,
            )
        )

    return result


class StudentWorkSummary(WorkSummary):
    materials: list[StudentMaterialSummary] = Field(default_factory=list[StudentMaterialSummary])
    archived: bool
    content_visible: bool
    tests_submitted: int = 0
    tests_published: int = 0
    next_test: StudentNextTest | None = None
    latest_result: StudentScore | None = None

    @classmethod
    def from_detail(cls, detail: WorkDetail) -> Self:
        submitted = 0
        scores: list[StudentScore] = []
        next_test: StudentNextTest | None = None

        for item in detail.work.items:
            if not detail.content_visible or not isinstance(item.snapshot, InteractiveTest):
                continue

            attempt = item.attempt

            if attempt and attempt.student_id != detail.student_id:
                continue

            if attempt and attempt.submission_time(detail.observed_at, detail.work.cancelled_at):
                submitted += 1
                score = PublishedScore.from_item(item)

                if score:
                    scores.append(StudentScore(item_id=item.id, **score.model_dump()))
            elif not next_test or (attempt and not next_test.started):
                next_test = StudentNextTest(
                    paper=item.paper,
                    item_id=item.id,
                    started=attempt is not None,
                    answered=len(attempt.answers) if attempt else 0,
                    total=len(item.snapshot.items),
                )

        return cls(
            **WorkSummary.from_work(detail.work).model_dump(),
            archived=detail.archived,
            content_visible=detail.content_visible,
            materials=library_items(detail),
            tests_submitted=submitted,
            tests_published=len(scores),
            next_test=next_test,
            latest_result=max(scores, key=lambda score: score.published_at, default=None),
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
