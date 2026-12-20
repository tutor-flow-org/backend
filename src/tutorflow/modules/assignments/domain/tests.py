"""Карточки вопросов, снимки и готовность интерактивного теста."""

import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from hashlib import sha256
from json import dumps
from uuid import UUID

from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.values import (
    DESCRIPTION_MAX_LENGTH,
    MAX_COLLECTIONS,
    TITLE_MAX_LENGTH,
    MaterialContent,
    clean_text,
    normalize_tags,
    unique_ids,
)


MAX_QUESTIONS = 100
MAX_OPTIONS = 20
MAX_OPTION_LENGTH = 2000
MAX_POINTS = 1000
MAX_TIME_LIMIT_SECONDS = 24 * 60 * 60
DEFAULT_TEST_TITLE = "Тест"
DEFAULT_QUESTION_TITLE = "Вопрос"


class AnswerType(StrEnum):
    FREE = "free"
    SHORT = "short"
    SINGLE = "single"
    MULTIPLE = "multiple"


def validate_points(points: int) -> None:
    if type(points) is not int or not 0 <= points <= MAX_POINTS:
        raise AssignmentError("invalid_assignment")


def is_answer_type(value: object) -> bool:
    return isinstance(value, AnswerType)


# Номер из банка. Произвольные тема и источник не передаются ученику.
_RUSSIAN_EXAM = (
    "Связь предложений",
    "Значение слова",
    "Стилистика текста",
    "Ударения",
    "Паронимы",
    "Лексические ошибки",
    "Формы слов",
    "Грамматические ошибки",
    "Корни слов",
    "Приставки",
    "Суффиксы",
    "Глаголы и причастия",
    "НЕ и НИ",
    "Правописание слов",
    "Н и НН",
    "Запятые в предложении",
    "Обособление",
    "Вводные конструкции",
    "Сложноподчинённые предложения",
    "Разные виды связи",
    "Пунктуационный анализ",
    "Средства выразительности",
    "Содержание текста",
    "Типы речи",
    "Лексический анализ",
    "Связь в тексте",
    "Сочинение",
)


@dataclass(frozen=True)
class QuestionSpec:
    content: MaterialContent | None
    answer_type: AnswerType = AnswerType.FREE
    options: tuple[str, ...] = ()
    correct_indices: tuple[int, ...] = ()
    points: int = 1
    private_note: str | None = None
    explanation: str | None = None
    source: str | None = None
    topic: str | None = None
    criteria: str | None = None
    answer_key: str | None = None

    def __post_init__(self) -> None:
        validate_points(self.points)

        if (
            not is_answer_type(self.answer_type)
            or len(self.options) > MAX_OPTIONS
            or len(self.correct_indices) > MAX_OPTIONS
            or any(type(index) is not int or index < 0 for index in self.correct_indices)
            or len(set(self.correct_indices)) != len(self.correct_indices)
        ):
            raise AssignmentError("invalid_assignment")

        options = tuple(clean_text(option, MAX_OPTION_LENGTH) for option in self.options)

        object.__setattr__(self, "options", options)

        for name in ("private_note", "explanation", "source", "topic", "criteria", "answer_key"):
            value = getattr(self, name)

            if value is not None:
                object.__setattr__(self, name, clean_text(value, DESCRIPTION_MAX_LENGTH) or None)

    @property
    def ready(self) -> bool:
        if self.content is None:
            return False

        if self.answer_type in (AnswerType.FREE, AnswerType.SHORT):
            return not self.options and not self.correct_indices

        return (
            len(self.options) >= 2
            and all(self.options)
            and len(set(self.options)) == len(self.options)
            and bool(self.correct_indices)
            and all(index < len(self.options) for index in self.correct_indices)
            and (self.answer_type is AnswerType.MULTIPLE or len(self.correct_indices) == 1)
        )

    def require_ready(self) -> None:
        if not self.ready:
            raise AssignmentError("assignment_question_incomplete")

    @property
    def exam_number(self) -> int | None:
        if self.topic in _RUSSIAN_EXAM and re.fullmatch(
            "ФИПИ ЕГЭ · [0-9A-F]{6}", self.source or ""
        ):
            return _RUSSIAN_EXAM.index(self.topic) + 1

        return None

    def automatic_points(self, selected_indices: tuple[int, ...]) -> int | None:
        self.require_ready()

        if self.answer_type in (AnswerType.FREE, AnswerType.SHORT):
            return None

        if (
            len(set(selected_indices)) != len(selected_indices)
            or any(
                type(index) is not int or not 0 <= index < len(self.options)
                for index in selected_indices
            )
            or self.answer_type is AnswerType.SINGLE
            and len(selected_indices) > 1
        ):
            raise AssignmentError("invalid_assignment")

        return self.points if set(selected_indices) == set(self.correct_indices) else 0


@dataclass(frozen=True)
class BankQuestion:
    id: UUID
    teacher_id: UUID
    title: str
    spec: QuestionSpec
    tags: tuple[str, ...] = ()
    collection_ids: tuple[UUID, ...] = ()

    def __post_init__(self) -> None:
        self.spec.require_ready()
        object.__setattr__(self, "title", clean_text(self.title, TITLE_MAX_LENGTH, required=True))
        object.__setattr__(self, "tags", normalize_tags(self.tags))
        object.__setattr__(self, "collection_ids", unique_ids(self.collection_ids, MAX_COLLECTIONS))


@dataclass(frozen=True)
class TestItem:
    id: UUID
    spec: QuestionSpec


@dataclass(frozen=True)
class InteractiveTest:
    id: UUID
    teacher_id: UUID
    title: str
    items: tuple[TestItem, ...] = ()
    time_limit_seconds: int | None = None
    shuffle: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", clean_text(self.title, TITLE_MAX_LENGTH, required=True))
        unique_ids(tuple(item.id for item in self.items), MAX_QUESTIONS)

        if self.time_limit_seconds is not None and (
            type(self.time_limit_seconds) is not int
            or not 1 <= self.time_limit_seconds <= MAX_TIME_LIMIT_SECONDS
        ):
            raise AssignmentError("invalid_assignment")

    @property
    def ready(self) -> bool:
        return bool(self.items) and all(item.spec.ready for item in self.items)

    @property
    def content_version(self) -> str:
        canonical = dumps(asdict(self), default=str, sort_keys=True, separators=(",", ":"))

        return sha256(canonical.encode()).hexdigest()

    def require_version(self, expected: str | None) -> None:
        if expected is not None and expected != self.content_version:
            raise AssignmentError("assignment_test_version_conflict")

    def require_ready(self) -> None:
        if not self.ready:
            raise AssignmentError("assignment_test_incomplete")

    @property
    def file_ids(self) -> tuple[UUID, ...]:
        return tuple(
            dict.fromkeys(
                file_id
                for item in self.items
                if item.spec.content is not None
                for file_id in item.spec.content.file_ids
            )
        )
