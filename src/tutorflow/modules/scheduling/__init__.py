"""Публичный снимок занятия для назначения учебной работы."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class AssignmentParticipant:
    card_id: UUID
    name: str


@dataclass(frozen=True)
class AssignmentLesson:
    id: UUID
    participants: tuple[AssignmentParticipant, ...]
    subject: str | None = None


class AssignmentLessons(Protocol):
    async def find_assignment_lesson(
        self, teacher_id: UUID, lesson_id: UUID, *, lock: bool = False
    ) -> AssignmentLesson | None: ...


__all__ = ["AssignmentParticipant", "AssignmentLesson", "AssignmentLessons"]
