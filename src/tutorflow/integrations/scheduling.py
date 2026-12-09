"""Общая транзакция Scheduling с публичными проекциями карточек и групп."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select, true
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tutorflow.integrations.cards import PostgresCardAccess
from tutorflow.modules.groups import GroupRecipients, LessonGroup, LessonGroupMember
from tutorflow.modules.groups.models import GroupModel, MembershipModel
from tutorflow.modules.groups.repository import GroupRepository
from tutorflow.modules.identity import Role
from tutorflow.modules.scheduling.application.availability_contracts import AvailabilityTransaction
from tutorflow.modules.scheduling.application.lesson_contracts import LessonTransaction
from tutorflow.modules.scheduling.application.series_contracts import SeriesTransaction
from tutorflow.modules.scheduling.infrastructure.persistence.availability_repository import (
    PostgresAvailabilityRepository,
)
from tutorflow.modules.scheduling.infrastructure.persistence.change_requests import (
    PostgresChangeRequests,
)
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_repository import (
    PostgresLessonsRepository,
)
from tutorflow.modules.scheduling.infrastructure.persistence.series_repository import (
    PostgresSeriesRepository,
)
from tutorflow.modules.students import ConfirmationRecipient, TeachingProfile
from tutorflow.modules.students.domain import SCHEDULING_RESPONSIBILITY
from tutorflow.modules.students.models import CardResponsibilityModel, ConnectionModel


class PostgresLessonCards(PostgresCardAccess):
    async def find_profile(self, card_id: UUID, profile_id: UUID) -> TeachingProfile | None:
        profile = await self.students.find_profile(card_id, profile_id)

        return (
            TeachingProfile(profile.id, profile.card_id, profile.price.amount, profile.subject)
            if profile
            else None
        )

    async def recipient(self, card_id: UUID) -> ConfirmationRecipient:
        rows = (
            await self.db.execute(
                select(
                    ConnectionModel.account_id,
                    ConnectionModel.role,
                    CardResponsibilityModel.account_id.is_not(None),
                )
                .outerjoin(
                    CardResponsibilityModel,
                    (CardResponsibilityModel.card_id == ConnectionModel.card_id)
                    & (CardResponsibilityModel.account_id == ConnectionModel.account_id)
                    & (CardResponsibilityModel.category == SCHEDULING_RESPONSIBILITY),
                )
                .where(ConnectionModel.card_id == card_id)
            )
        ).all()
        responsible = next((row for row in rows if row[2]), None)

        return ConfirmationRecipient(
            bool(rows),
            responsible[0] if responsible else None,
            Role(responsible[1]) if responsible else None,
        )


class PostgresLessonGroups:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.groups = GroupRepository(db)

    async def find(self, group_id: UUID, teacher_id: UUID, *, lock: bool) -> LessonGroup | None:
        group = await self.groups.find(group_id, teacher_id, lock=lock)

        return (
            LessonGroup(group.id, group.teacher_id, group.name, group.archived) if group else None
        )

    async def members(self, group_id: UUID, limit: int) -> tuple[LessonGroupMember, ...]:
        members = await self.groups.list_members(group_id, None, limit)

        return tuple(LessonGroupMember(member.card_id, member.price.amount) for member in members)

    async def recipient_groups(
        self, group_ids: tuple[UUID, ...], teacher_id: UUID, limit: int, *, lock: bool
    ) -> dict[UUID, GroupRecipients]:
        if not group_ids:
            return {}

        query = (
            select(GroupModel)
            .where(GroupModel.id.in_(group_ids), GroupModel.teacher_id == teacher_id)
            .order_by(GroupModel.id)
        )

        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)

        groups = {
            group.id: LessonGroup(group.id, group.teacher_id, group.name, group.archived)
            for group in await self.db.scalars(query)
        }

        if not groups:
            return {}

        # LIMIT применяется к каждой группе отдельно, как при одиночном чтении.
        members = (
            select(MembershipModel.card_id)
            .where(MembershipModel.group_id == GroupModel.id)
            .order_by(MembershipModel.card_id)
            .limit(limit)
            .lateral()
        )
        cards: dict[UUID, list[UUID]] = {group_id: [] for group_id in groups}
        rows = await self.db.execute(
            select(GroupModel.id, members.c.card_id)
            .join(members, true())
            .where(GroupModel.id.in_(groups), GroupModel.teacher_id == teacher_id)
            .order_by(GroupModel.id, members.c.card_id)
        )

        for group_id, card_id in rows:
            cards[group_id].append(card_id)

        return {
            group_id: GroupRecipients(group, tuple(cards[group_id]))
            for group_id, group in groups.items()
        }

    async def prices(self, group_id: UUID, card_ids: tuple[UUID, ...]) -> dict[UUID, Decimal]:
        if not card_ids:
            return {}

        rows = await self.db.execute(
            select(MembershipModel.card_id, MembershipModel.amount).where(
                MembershipModel.group_id == group_id, MembershipModel.card_id.in_(card_ids)
            )
        )

        return {card_id: amount for card_id, amount in rows}


class PostgresLessonsUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[LessonTransaction]:
        async with self.sessions.begin() as db:
            yield LessonTransaction(
                PostgresLessonsRepository(db),
                PostgresLessonCards(db),
                PostgresLessonGroups(db),
                PostgresChangeRequests(db),
            )


class PostgresSeriesUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[SeriesTransaction]:
        async with self.sessions.begin() as db:
            yield SeriesTransaction(
                PostgresLessonsRepository(db),
                PostgresLessonCards(db),
                PostgresLessonGroups(db),
                PostgresChangeRequests(db),
                PostgresSeriesRepository(db),
            )


class PostgresAvailabilityUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[AvailabilityTransaction]:
        async with self.sessions.begin() as db:
            yield AvailabilityTransaction(
                PostgresLessonsRepository(db),
                PostgresLessonCards(db),
                PostgresLessonGroups(db),
                PostgresChangeRequests(db),
                PostgresSeriesRepository(db),
                PostgresAvailabilityRepository(db),
            )
