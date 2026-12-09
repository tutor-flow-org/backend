"""Сборка сервиса групп с общей PostgreSQL-транзакцией карточек."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from tutorflow.integrations.cards import PostgresCardAccess
from tutorflow.modules.groups.repository import GroupRepository
from tutorflow.modules.groups.service import GroupService, GroupTransaction


def build_groups(engine: AsyncEngine) -> GroupService:
    sessions = async_sessionmaker(engine, expire_on_commit=False)


    @asynccontextmanager
    async def transaction() -> AsyncGenerator[GroupTransaction]:
        async with sessions.begin() as db:
            yield GroupTransaction(GroupRepository(db), PostgresCardAccess(db))


    return GroupService(transaction)
