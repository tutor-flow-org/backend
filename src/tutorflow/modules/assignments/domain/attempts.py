"""Попытка выполнения одного выданного теста."""

import re
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from .exceptions import AssignmentError
from .tests import AnswerType, InteractiveTest, TestItem
from .values import DESCRIPTION_MAX_LENGTH, clean_text


type TestAnswer = str | tuple[int, ...]


def normalized_answer(value: str, *, unordered_digits: bool = False) -> str:
    text = " ".join(value.casefold().split())

    if unordered_digits and re.fullmatch("[1-9]+", text):
        return "".join(sorted(text))

    if re.fullmatch(r"[+−-]?[0-9]+(?:[.,][0-9]+)?", text):
        return text.replace(",", ".").replace("−", "-")

    return text


@dataclass(frozen=True)
class TestAttempt:
    student_id: UUID
    question_order: tuple[UUID, ...]
    expires_at: datetime | None
    answers: dict[UUID, TestAnswer]
    revision: int = 1
    submitted_at: datetime | None = None
    normalized_keys: bool = True

    def review_points(self, test: InteractiveTest, *, paper: bool) -> dict[UUID, int]:
        if paper:
            return {}

        points = self.automatic_points(test)

        points.update({q.id: 0 for q in test.items if q.id not in self.answers})

        return points

    def automatic_points(self, test: InteractiveTest) -> dict[UUID, int]:
        points: dict[UUID, int] = {}

        for question in test.items:
            answer = self.answers.get(question.id)
            score = question.spec.automatic_points(answer if isinstance(answer, tuple) else ())

            if question.spec.answer_type is AnswerType.SHORT and question.spec.answer_key:
                key = question.spec.answer_key
                matched = False

                if isinstance(answer, str) and answer.strip():
                    if self.normalized_keys:
                        unordered = question.spec.exam_number in (4, 17)
                        value = normalized_answer(answer, unordered_digits=unordered)
                        matched = any(
                            value == normalized_answer(line, unordered_digits=unordered)
                            for line in key.splitlines()
                        )
                    else:
                        matched = answer.strip().casefold() == key.strip().casefold()

                score = question.spec.points if matched else 0

            if score is not None:
                points[question.id] = score

        return points

    def submission_time(self, now: datetime, cancelled_at: datetime | None) -> datetime | None:
        if self.submitted_at is not None:
            return self.submitted_at

        if (
            self.expires_at is not None
            and self.expires_at <= now
            and (cancelled_at is None or self.expires_at <= cancelled_at)
        ):
            return self.expires_at

        return None

    def answer(self, question: TestItem, value: TestAnswer | None, revision: int) -> TestAttempt:
        if self.revision != revision:
            raise AssignmentError("work_conflict")

        answers = dict(self.answers)

        if question.spec.answer_type in (AnswerType.SINGLE, AnswerType.MULTIPLE):
            if value is not None and not isinstance(value, tuple):
                raise AssignmentError("invalid_assignment")

            if value:
                question.spec.automatic_points(value)
        else:
            if value is not None and not isinstance(value, str):
                raise AssignmentError("invalid_assignment")

            if value:
                value = clean_text(value, DESCRIPTION_MAX_LENGTH)

        if value:
            answers[question.id] = value
        else:
            answers.pop(question.id, None)

        if answers == self.answers:
            return self

        return replace(self, answers=answers, revision=self.revision + 1)

    def submit(self, now: datetime, revision: int) -> TestAttempt:
        if self.revision != revision:
            raise AssignmentError("work_conflict")

        return replace(self, submitted_at=now, revision=self.revision + 1)
