"""Порт предложений агента и проверка страниц бумажной работы."""

from base64 import b64decode
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from tutorflow.modules.assignments.domain.attempts import TestAttempt
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.tests import InteractiveTest, QuestionSpec
from tutorflow.modules.assignments.domain.work import MaterialSnapshot

from .contracts import Download, FileValidator


MAX_PAGES = 12

type PreparationMode = Literal["extract", "compose", "replace"]


@dataclass(frozen=True)
class SourceMaterial:
    material: MaterialSnapshot
    files: tuple[Download, ...]


@dataclass(frozen=True)
class Suggestion:
    question_id: UUID
    points: int
    topic: str
    comment: str
    uncertain: bool


class StudyAgent(Protocol):
    async def prepare(
        self, mode: PreparationMode, sources: list[SourceMaterial], original: QuestionSpec | None
    ) -> list[QuestionSpec]: ...

    async def review(
        self, test: InteractiveTest, attempt: TestAttempt, pages: list[str]
    ) -> list[Suggestion]: ...


EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
}


async def validate_pages(pages: tuple[str, ...], validator: FileValidator, limit: int) -> None:
    if not 1 <= len(pages) <= MAX_PAGES:
        raise AssignmentError("invalid_assignment_file")

    for page in pages:
        header, sep, encoded = page.partition(";base64,")
        mime = header.removeprefix("data:")

        if not sep or header != "data:" + mime or mime not in EXTENSIONS:
            raise AssignmentError("invalid_assignment_file")

        try:
            data = b64decode(encoded, validate=True)
        except ValueError as exc:
            raise AssignmentError("invalid_assignment_file") from exc

        if (
            not 1 <= len(data) <= limit
            or await validator.validate("page." + EXTENSIONS[mime], mime, data) != mime
        ):
            raise AssignmentError("invalid_assignment_file")
