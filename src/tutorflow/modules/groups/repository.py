"""PostgreSQL-операции собственного агрегата группы без управления commit."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tutorflow.modules.groups.domain import Group, GroupOverview, Member, Participation, Price
from tutorflow.modules.groups.models import GroupModel, MembershipModel


def group_value(row: GroupModel) -> Group:
    return Group(row.id, row.teacher_id, row.name, row.notes, row.archived)


def member_value(row: MembershipModel) -> Member:
    return Member(row.group_id, row.teacher_id, row.card_id, Price(row.amount))


def participation_value(group: GroupModel, member: MembershipModel) -> Participation:
    return Participation(
        group.id, group.teacher_id, group.name, group.archived, member.card_id, member.amount
    )


class GroupRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def add(self, group: Group) -> None:
        self.db.add(
            GroupModel(
                id=group.id,
                teacher_id=group.teacher_id,
                name=group.name,
                notes=group.notes,
                archived=group.archived,
            )
        )
        await self.db.flush()

    async def find(self, group_id: UUID, teacher_id: UUID, *, lock: bool) -> Group | None:
        query = (
            select(GroupModel)
            .where(GroupModel.id == group_id, GroupModel.teacher_id == teacher_id)
            .execution_options(populate_existing=True)
        )

        if lock:
            query = query.with_for_update()

        row = await self.db.scalar(query)

        return group_value(row) if row else None

    async def save(self, group: Group) -> None:
        await self.db.execute(
            update(GroupModel)
            .where(GroupModel.id == group.id)
            .values(name=group.name, notes=group.notes, archived=group.archived)
        )

    async def delete(self, group_id: UUID) -> None:
        await self.db.execute(delete(GroupModel).where(GroupModel.id == group_id))

    async def overview(self, group: Group) -> GroupOverview:
        total = await self.db.scalar(
            select(func.sum(MembershipModel.amount)).where(MembershipModel.group_id == group.id)
        )

        return GroupOverview(group, total if total is not None else Decimal("0.00"))

    async def list_groups(
        self, teacher_id: UUID, archived: bool, after_id: UUID | None, limit: int
    ) -> list[GroupOverview]:
        query = (
            select(GroupModel, func.coalesce(func.sum(MembershipModel.amount), 0))
            .outerjoin(MembershipModel, MembershipModel.group_id == GroupModel.id)
            .where(GroupModel.teacher_id == teacher_id)
        )

        if not archived:
            query = query.where(GroupModel.archived.is_(False))

        if after_id is not None:
            query = query.where(GroupModel.id > after_id)

        rows = await self.db.execute(
            query.group_by(GroupModel.id).order_by(GroupModel.id).limit(limit)
        )

        return [GroupOverview(group_value(row), amount) for row, amount in rows]

    async def find_member(self, group_id: UUID, card_id: UUID) -> Member | None:
        row = await self.db.get(MembershipModel, (group_id, card_id))

        return member_value(row) if row else None

    async def add_member(self, member: Member) -> None:
        self.db.add(
            MembershipModel(
                group_id=member.group_id,
                card_id=member.card_id,
                teacher_id=member.teacher_id,
                amount=member.price.amount,
            )
        )
        await self.db.flush()

    async def save_member(self, member: Member) -> None:
        await self.db.execute(
            update(MembershipModel)
            .where(
                MembershipModel.group_id == member.group_id,
                MembershipModel.card_id == member.card_id,
            )
            .values(amount=member.price.amount)
        )

    async def delete_member(self, group_id: UUID, card_id: UUID) -> None:
        await self.db.execute(
            delete(MembershipModel).where(
                MembershipModel.group_id == group_id, MembershipModel.card_id == card_id
            )
        )

    async def remove_card(self, card_id: UUID) -> None:
        await self.db.execute(delete(MembershipModel).where(MembershipModel.card_id == card_id))

    async def list_members(self, group_id: UUID, after_id: UUID | None, limit: int) -> list[Member]:
        query = select(MembershipModel).where(MembershipModel.group_id == group_id)

        if after_id is not None:
            query = query.where(MembershipModel.card_id > after_id)

        rows = await self.db.scalars(query.order_by(MembershipModel.card_id).limit(limit))

        return [member_value(row) for row in rows]

    async def participations(
        self, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[Participation]:
        query = (
            select(GroupModel, MembershipModel)
            .join(MembershipModel, MembershipModel.group_id == GroupModel.id)
            .where(MembershipModel.card_id == card_id)
        )

        if after_id is not None:
            query = query.where(GroupModel.id > after_id)

        rows = await self.db.execute(query.order_by(GroupModel.id).limit(limit))

        return [participation_value(group, member) for group, member in rows]

    async def find_participation(self, card_id: UUID, group_id: UUID) -> Participation | None:
        row = (
            await self.db.execute(
                select(GroupModel, MembershipModel)
                .join(MembershipModel, MembershipModel.group_id == GroupModel.id)
                .where(MembershipModel.card_id == card_id, GroupModel.id == group_id)
            )
        ).one_or_none()

        return participation_value(row[0], row[1]) if row else None
