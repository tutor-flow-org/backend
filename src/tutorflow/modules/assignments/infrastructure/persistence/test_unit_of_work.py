"""Транзакции конструктора тестов и совместного банка материалов."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from tutorflow.modules.assignments.infrastructure.persistence.test_repository import (
    PostgresTestsRepository,
)


class PostgresTestsUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[PostgresTestsRepository]:
        async with self.sessions.begin() as db:
            yield PostgresTestsRepository(db)
