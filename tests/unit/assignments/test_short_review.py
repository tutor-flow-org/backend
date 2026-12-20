"""Ключи для разных поколений попыток, автопроверка и ручная корректировка."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from tutorflow.modules.assignments.domain.attempts import TestAttempt as Attempt
from tutorflow.modules.assignments.domain.reviews import review_test
from tutorflow.modules.assignments.domain.tests import AnswerType, InteractiveTest, QuestionSpec
from tutorflow.modules.assignments.domain.tests import TestItem as Item
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.infrastructure.persistence.work_repository import decode_attempt


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (" Нью   ЙОРК ", 2),
        ("ньюйорк", 0),
        ("New York", 2),
        ("−1.25", 2),
        ("-1,25", 2),
        ("1.25", 0),
        ("1.2.3", 0),
        ("12", 0),
        ("1 2", 2),
        ("1.20", 0),
        ("ст. 1.2", 0),
        ("", 0),
    ],
)
def test_short_variants(answer: str, expected: int):
    key = "Нью Йорк\nNew York\n-1,25\n1 2\n1,2,3\nст. 1,2\n1,2"
    q = Item(
        uuid4(),
        QuestionSpec(MaterialContent("Ответ"), AnswerType.SHORT, answer_key=key, points=2),
    )
    test = InteractiveTest(uuid4(), uuid4(), "Тест", (q,))
    attempt = Attempt(uuid4(), (q.id,), None, {q.id: answer})

    assert attempt.automatic_points(test) == {q.id: expected}

    result = review_test(test, attempt, None, 0, {}, None, datetime.now(UTC))

    assert result.published and result.published.points == {q.id: expected}

    corrected = review_test(test, attempt, result, 1, {q.id: 1}, None, datetime.now(UTC))

    assert corrected.published and corrected.published.points == {q.id: 1}


def test_historical_attempt_keeps_the_original_comparison():
    q = Item(uuid4(), QuestionSpec(MaterialContent("Ответ"), AnswerType.SHORT, answer_key="1,5"))
    test = InteractiveTest(uuid4(), uuid4(), "Тест", (q,))
    attempt = decode_attempt(
        {
            "student_id": str(uuid4()),
            "question_order": [str(q.id)],
            "expires_at": None,
            "answers": {str(q.id): "1.5"},
            "revision": 3,
            "submitted_at": "2026-03-01T10:00:00Z",
        }
    )

    assert attempt and attempt.automatic_points(test) == {q.id: 0}
