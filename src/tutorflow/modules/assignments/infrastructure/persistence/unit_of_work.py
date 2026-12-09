"""Транзакции PostgreSQL для личного банка заданий."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from tutorflow.modules.assignments.infrastructure.persistence.repository import (
    PostgresAssignmentsRepository,
)


class PostgresAssignmentsUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[PostgresAssignmentsRepository]:
        async with self.sessions.begin() as db:
            yield PostgresAssignmentsRepository(db)
