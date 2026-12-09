"""Общая транзакция Assignments с публичными проекциями карточек, групп и занятий."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tutorflow.integrations.cards import PostgresCardAccess
from tutorflow.integrations.scheduling import PostgresLessonGroups
from tutorflow.modules.assignments.application.work_contracts import WorkTransaction
from tutorflow.modules.assignments.infrastructure.persistence.work_repository import (
    PostgresWorkRepository,
)
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_repository import (
    PostgresLessonsRepository,
)
from tutorflow.modules.scheduling.public import AssignmentLesson, AssignmentParticipant


class PostgresAssignmentLessons:
    def __init__(self, db: AsyncSession) -> None:
        self.lessons = PostgresLessonsRepository(db)

    async def find_assignment_lesson(
        self, teacher_id: UUID, lesson_id: UUID, *, lock: bool = False
    ) -> AssignmentLesson | None:
        lesson = await self.lessons.find(lesson_id, teacher_id, lock=lock)

        if lesson is None:
            return None

        return AssignmentLesson(
            lesson.id,
            tuple(AssignmentParticipant(item.card_id, item.name) for item in lesson.participants),
        )


class PostgresWorkUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[WorkTransaction]:
        async with self.sessions.begin() as db:
            yield WorkTransaction(
                PostgresWorkRepository(db),
                PostgresCardAccess(db),
                PostgresLessonGroups(db),
                PostgresAssignmentLessons(db),
            )
