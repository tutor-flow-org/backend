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
from tutorflow.modules.assignments.presentation.http.test_schemas import TestPreview as Preview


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


@pytest.mark.parametrize(
    ("source", "topic", "answer", "number", "score"),
    [
        ("ФИПИ ЕГЭ · ABC123", "Ударения", "431", 4, 1),
        ("ФИПИ ЕГЭ · ABC123", "Обособление", "431", 17, 1),
        ("ФИПИ ЕГЭ · ABC123", "Ударения", "1344", 4, 0),
        ("ФИПИ ЕГЭ · ABC123", "Паронимы", "431", 5, 0),
        ("ФИПИ ЕГЭ · ABC123", "Грамматические ошибки", "431", 8, 0),
        ("Свой тест", "Ударения", "431", None, 0),
        ("ФИПИ ЕГЭ · ABC123", "Другое", "134", None, 1),
    ],
)
def test_russian_exam_preview_and_scoring(source, topic, answer, number, score):
    spec = QuestionSpec(
        MaterialContent("Задание"),
        AnswerType.SHORT,
        source=source,
        topic=topic,
        private_note="Только учителю",
        answer_key="134",
    )
    q = Item(uuid4(), spec)
    test = InteractiveTest(uuid4(), uuid4(), "Тест", (q,))
    attempt = Attempt(uuid4(), (q.id,), None, {q.id: answer})
    preview = Preview.from_test(test).items[0]

    assert preview.exam_number == number
    assert not {"topic", "source", "private_note", "answer_key"} & preview.model_dump().keys()
    assert attempt.automatic_points(test) == {q.id: score}
