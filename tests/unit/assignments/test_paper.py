"""Границы бумажной сдачи, раздельные проекции ученика и преподавателя."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from tutorflow.modules.assignments.application.study import validate_pages
from tutorflow.modules.assignments.application.work_contracts import WorkDetail
from tutorflow.modules.assignments.domain.attempts import TestAttempt as Attempt
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.reviews import review_test
from tutorflow.modules.assignments.domain.tests import InteractiveTest, QuestionSpec
from tutorflow.modules.assignments.domain.tests import TestItem as Item
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.domain.work import Work, WorkItem
from tutorflow.modules.assignments.infrastructure.persistence.work_models import WorkItemRow
from tutorflow.modules.assignments.infrastructure.persistence.work_repository import (
    decode_item,
    encode_item,
)
from tutorflow.modules.assignments.infrastructure.validation import SafeFileValidator
from tutorflow.modules.assignments.presentation.http.work_schemas import (
    StudentItemView,
    TeacherWorkSummary,
)


def test_paper_snapshot_and_publication():
    now = datetime.now(UTC)
    q = Item(
        uuid4(),
        QuestionSpec(
            MaterialContent("Условие"),
            topic="Тема",
            source="Личный файл",
            criteria="Шаги",
            answer_key="Ключ",
        ),
    )
    test = InteractiveTest(uuid4(), uuid4(), "Вариант", (q,))
    item = WorkItem(uuid4(), test, paper=True)
    kind, data = encode_item(item)
    restored = decode_item(WorkItemRow(item_id=item.id, kind=kind, snapshot=data))

    assert restored == item

    student_id = uuid4()
    attempt = Attempt(student_id, (q.id,), None, {}, submitted_at=now)
    item = replace(item, attempt=attempt, started_at=now)
    work = Work(
        uuid4(), uuid4(), test.teacher_id, uuid4(), None, "Работа", now, now, None, True, (item,)
    )
    detail = WorkDetail(work, False, True, now, student_id)
    before = StudentItemView.from_item(item, detail)

    assert before.paper_version == test.content_version
    assert before.result is None
    assert all(value not in before.model_dump_json() for value in ("Ключ", "Шаги", "Личный файл"))

    summary = TeacherWorkSummary.with_progress(work, now).progress[0]

    assert not summary.questions
    assert summary.paper and summary.started
    assert not summary.has_unpublished_changes

    review = review_test(
        test, attempt, None, 0, {q.id: 1}, None, now, {q.id: "Верно"}, {q.id: "Алгебра"}, paper=True
    )
    item = replace(item, review=review)
    after = StudentItemView.from_item(item, detail)

    assert after.result and after.result.keys[q.id].answer_key == "Ключ"
    assert after.result.keys[q.id].comment == "Верно"
    assert StudentItemView.from_item(item, replace(detail, student_id=uuid4())).result is None

    progress = TeacherWorkSummary.with_progress(replace(work, items=(item,)), now).progress[0]

    assert progress.questions[0].topic == "Алгебра"

    row = TeacherWorkSummary.with_progress(
        replace(work, items=(item,)), now, include_questions=False
    ).progress[0]

    assert row.submitted_at == row.published_at == now
    assert row.questions == []


def test_progress_follows_attempt_order():
    now = datetime.now(UTC)
    first, second = (Item(uuid4(), QuestionSpec(MaterialContent(text))) for text in ("Один", "Два"))
    test = InteractiveTest(uuid4(), uuid4(), "Тест", (first, second), shuffle=True)
    attempt = Attempt(uuid4(), (second.id, first.id), None, {}, submitted_at=now)
    review = review_test(test, attempt, None, 0, {first.id: 1, second.id: 0}, None, now)
    item = WorkItem(uuid4(), test, attempt=attempt, review=review, started_at=now)
    work = Work(
        uuid4(), uuid4(), test.teacher_id, uuid4(), None, "Работа", now, now, None, True, (item,)
    )
    questions = TeacherWorkSummary.with_progress(work, now).progress[0].questions

    assert [(q.number, q.id, q.points) for q in questions] == [(1, second.id, 0), (2, first.id, 1)]


def test_page_count_signature_and_size():
    async def check():
        validator = SafeFileValidator()

        try:
            page = "data:image/png;base64,iVBORw0KGgo="

            await validate_pages((page,), validator, 100)

            for pages in [
                (),
                (page,) * 13,
                ("data:image/png;base64,QQ==",),
                ("data:text/html;base64,QQ==",),
                ("data:image/png;base64,!",),
            ]:
                with pytest.raises(AssignmentError, match="invalid_assignment_file"):
                    await validate_pages(pages, validator, 100)

            with pytest.raises(AssignmentError, match="invalid_assignment_file"):
                await validate_pages((page,), validator, 1)
        finally:
            await validator.aclose()


    asyncio.run(check())
