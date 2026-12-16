"""Проверки сохранённых ответов и правила автоматической сдачи."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from tutorflow.modules.assignments.domain.attempts import TestAttempt as Attempt
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.tests import AnswerType, QuestionSpec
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
