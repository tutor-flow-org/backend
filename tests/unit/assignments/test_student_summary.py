"""Личная сводка для главной ученика, без ключей и чужих попыток."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from tutorflow.modules.assignments.application.work_contracts import WorkDetail
from tutorflow.modules.assignments.domain.attempts import TestAttempt as Attempt
from tutorflow.modules.assignments.domain.reviews import PublishedReview
from tutorflow.modules.assignments.domain.reviews import TestReview as Review
from tutorflow.modules.assignments.domain.tests import InteractiveTest, QuestionSpec
from tutorflow.modules.assignments.domain.tests import TestItem as Item
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.domain.work import Work, WorkItem
from tutorflow.modules.assignments.presentation.http.work_schemas import StudentWorkSummary


def student_detail():
    now = datetime(2026, 12, 16, tzinfo=UTC)
    questions = tuple(Item(uuid4(), QuestionSpec(MaterialContent(str(i)))) for i in range(2))
    test = InteractiveTest(uuid4(), uuid4(), "Тест", questions)
    attempt = Attempt(
        uuid4(),
        tuple(q.id for q in questions),
        now + timedelta(minutes=5),
        {questions[0].id: "Ответ"},
    )
    score = PublishedReview({questions[0].id: 1}, "Опубликовано", now, 1)
    first = WorkItem(
        uuid4(), test, now, attempt.submit(now, attempt.revision), Review({}, "Черновик", 2, score)
    )
    second = WorkItem(uuid4(), replace(test, id=uuid4()), now, attempt)
    work = Work(
        uuid4(), uuid4(), uuid4(), uuid4(), None, "Работа", now, now, None, False, (first, second)
    )

    return WorkDetail(work, False, True, now, attempt.student_id)


def test_progress_and_public_score_are_independent_in_mixed_work():
    detail = student_detail()
    row = StudentWorkSummary.from_detail(detail)

    assert row.next_test is not None
    assert row.next_test.item_id == detail.work.items[1].id
    assert row.next_test.started and row.next_test.answered == 1 and row.next_test.total == 2
    assert row.latest_result is not None
    assert row.latest_result.comment == "Опубликовано"
    assert row.latest_result.points == 1
    assert "keys" not in row.latest_result.model_dump()

    expired = StudentWorkSummary.from_detail(
        replace(detail, observed_at=detail.observed_at + timedelta(minutes=5))
    )

    assert expired.next_test is None
    assert expired.tests_submitted == 2 and expired.tests_published == 1


def test_hidden_work_and_relinked_student_do_not_expose_progress():
    detail = student_detail()

    for other in (replace(detail, content_visible=False), replace(detail, student_id=uuid4())):
        row = StudentWorkSummary.from_detail(other)

        assert row.next_test is None and row.latest_result is None
        assert row.tests_published == row.tests_submitted == 0


def test_paper_flag_only_on_visible_next_test():
    detail = student_detail()
    paper = replace(detail.work.items[1], paper=True, attempt=None, started_at=None)
    detail = replace(detail, work=replace(detail.work, items=(paper,)))
    row = StudentWorkSummary.from_detail(detail)

    assert row.next_test and row.next_test.paper
    assert StudentWorkSummary.from_detail(replace(detail, content_visible=False)).next_test is None
