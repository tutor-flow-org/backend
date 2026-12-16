"""Проверки сохранённых ответов и правила автоматической сдачи."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from tutorflow.modules.assignments.domain.attempts import TestAttempt as Attempt
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.reviews import review_test
from tutorflow.modules.assignments.domain.tests import AnswerType, InteractiveTest, QuestionSpec
from tutorflow.modules.assignments.domain.tests import TestItem as Item
from tutorflow.modules.assignments.domain.values import MaterialContent


def test_timed_submission_uses_only_saved_answers_at_the_deadline():
    now = datetime(2026, 12, 16, tzinfo=UTC)
    deadline = now + timedelta(minutes=5)
    choice = Item(
        uuid4(),
        QuestionSpec(MaterialContent("Выберите ответ"), AnswerType.SINGLE, ("Да", "Нет"), (0,)),
    )
    skipped = Item(uuid4(), QuestionSpec(MaterialContent("Объясните")))
    attempt = Attempt(uuid4(), (skipped.id, choice.id), deadline, {})

    saved = attempt.answer(choice, (0,), 1)

    assert saved.revision == 2
    assert saved.question_order == (skipped.id, choice.id)
    assert saved.submission_time(now, None) is None
    assert saved.submission_time(deadline, None) == deadline
    assert saved.submission_time(deadline, now) is None
    assert saved.answers == {choice.id: (0,)}
    assert attempt.answers == {}

    with pytest.raises(AssignmentError, match="work_conflict"):
        saved.answer(choice, (1,), 1)


def test_answer_can_be_removed_and_invalid_choice_is_rejected():
    question = Item(
        uuid4(),
        QuestionSpec(MaterialContent("Выберите ответ"), AnswerType.SINGLE, ("Да", "Нет"), (0,)),
    )
    attempt = Attempt(uuid4(), (question.id,), None, {})

    with pytest.raises(AssignmentError, match="invalid_assignment"):
        attempt.answer(question, (0, 1), 1)

    with pytest.raises(AssignmentError, match="invalid_assignment"):
        attempt.answer(question, "Да", 1)

    saved = attempt.answer(question, (1,), 1)
    cleared = saved.answer(question, None, saved.revision)
    now = datetime(2026, 12, 16, tzinfo=UTC)
    sent = cleared.submit(now, cleared.revision)

    assert sent.answers == {}
    assert sent.submission_time(now + timedelta(minutes=2), None) == now


def test_review_requires_manual_scores_and_preserves_published_result_until_republication():
    now = datetime(2026, 12, 17, tzinfo=UTC)
    choice = Item(
        uuid4(),
        QuestionSpec(MaterialContent("Выберите"), AnswerType.MULTIPLE, ("А", "Б", "В"), (0, 2), 3),
    )
    text = Item(uuid4(), QuestionSpec(MaterialContent("Объясните"), points=4))
    skipped = Item(uuid4(), QuestionSpec(MaterialContent("Необязательно"), points=2))
    test = InteractiveTest(uuid4(), uuid4(), "Тест", (choice, text, skipped))
    attempt = Attempt(
        uuid4(),
        (text.id, choice.id, skipped.id),
        None,
        {choice.id: (2, 0), text.id: "Доказательство"},
    )

    with pytest.raises(AssignmentError, match="work_review_incomplete"):
        review_test(test, attempt, None, 0, {}, None, now)

    with pytest.raises(AssignmentError, match="invalid_work_review"):
        review_test(test, attempt, None, 0, {choice.id: 1}, None, None)

    with pytest.raises(AssignmentError, match="invalid_work_review"):
        review_test(test, attempt, None, 0, {text.id: 5}, None, None)

    published = review_test(test, attempt, None, 0, {text.id: 2}, "Комментарий", now)

    assert published.published is not None
    assert published.published.points == {choice.id: 3, text.id: 2, skipped.id: 0}

    draft = review_test(test, attempt, published, 1, {text.id: 4}, "Исправление", None)

    assert draft.published == published.published
    assert draft.manual_points == {text.id: 4}

    with pytest.raises(AssignmentError, match="work_conflict"):
        review_test(test, attempt, draft, 1, {text.id: 2}, None, now)

    corrected = review_test(test, attempt, draft, 2, {text.id: 4}, "Исправление", now)

    assert corrected.published is not None
    assert corrected.published.points == {choice.id: 3, text.id: 4, skipped.id: 0}
    assert attempt.answers[text.id] == "Доказательство"
