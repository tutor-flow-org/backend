"""Сценарии групп и членства в общей транзакции с карточками учеников."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from uuid import UUID

from tutorflow.modules.groups.domain import (
    Group,
    GroupError,
    GroupOverview,
    Member,
    MemberOverview,
    Participation,
    Price,
)
from tutorflow.modules.groups.repository import GroupRepository
from tutorflow.modules.identity.public import Actor, Role
from tutorflow.modules.students.public import CardAccess


PAGE_MAX_SIZE = 100
DEFAULT_PAGE_SIZE = 50


@dataclass(frozen=True)
class GroupTransaction:
    groups: GroupRepository
    cards: CardAccess


def require_teacher(actor: Actor) -> None:
    if actor.role is not Role.TEACHER:
        raise GroupError("teacher_required")


def require_page_size(limit: int) -> None:
    if not 1 <= limit <= PAGE_MAX_SIZE:
        raise GroupError("invalid_group_data")


async def owned_group(
    unit: GroupTransaction, actor: Actor, group_id: UUID, *, lock: bool = True
) -> Group:
    require_teacher(actor)

    group = await unit.groups.find(group_id, actor.account_id, lock=lock)

    if group is None:
        raise GroupError("group_not_found")

    return group


class GroupService:
    def __init__(
        self, transaction: Callable[[], AbstractAsyncContextManager[GroupTransaction]]
    ) -> None:
        self.transaction = transaction

    async def create(self, actor: Actor, name: str, notes: str | None) -> GroupOverview:
        require_teacher(actor)

        group = Group.create(actor.account_id, name, notes)

        async with self.transaction() as unit:
            await unit.groups.add(group)

            return await unit.groups.overview(group)

    async def get(self, actor: Actor, group_id: UUID) -> GroupOverview:
        async with self.transaction() as unit:
            group = await owned_group(unit, actor, group_id, lock=False)

            return await unit.groups.overview(group)

    async def list_groups(
        self, actor: Actor, archived: bool, after_id: UUID | None, limit: int
    ) -> list[GroupOverview]:
        require_teacher(actor)
        require_page_size(limit)

        async with self.transaction() as unit:
            return await unit.groups.list_groups(actor.account_id, archived, after_id, limit + 1)

    async def update(
        self, actor: Actor, group_id: UUID, fields: dict[str, str | None]
    ) -> GroupOverview:
        async with self.transaction() as unit:
            group = (await owned_group(unit, actor, group_id)).change(fields)

            await unit.groups.save(group)

            return await unit.groups.overview(group)

    async def archive(self, actor: Actor, group_id: UUID, archived: bool) -> GroupOverview:
        async with self.transaction() as unit:
            group = (await owned_group(unit, actor, group_id)).set_archived(archived)

            await unit.groups.save(group)

            return await unit.groups.overview(group)

    async def delete(self, actor: Actor, group_id: UUID) -> None:
        async with self.transaction() as unit:
            group = await owned_group(unit, actor, group_id)

            await unit.groups.delete(group.id)

    async def add_member(
        self, actor: Actor, group_id: UUID, card_id: UUID, price: Price
    ) -> MemberOverview:
        require_teacher(actor)

        async with self.transaction() as unit:
            card = await unit.cards.find_owned(card_id, actor.account_id, lock=True)

            if card is None:
                raise GroupError("student_card_not_found")

            if card.archived:
                raise GroupError("student_card_archived")

            group = await owned_group(unit, actor, group_id)

            group.require_active()

            if await unit.groups.find_member(group.id, card.id) is not None:
                raise GroupError("group_member_exists")

            member = Member(group.id, actor.account_id, card.id, price)

            await unit.groups.add_member(member)

            return MemberOverview(member, card.name)

    async def update_member(
        self, actor: Actor, group_id: UUID, card_id: UUID, price: Price
    ) -> Member:
        async with self.transaction() as unit:
            group = await owned_group(unit, actor, group_id)

            group.require_active()

            member = await unit.groups.find_member(group.id, card_id)

            if member is None:
                raise GroupError("group_member_not_found")

            member = replace(member, price=price)

            await unit.groups.save_member(member)

            return member

    async def remove_member(self, actor: Actor, group_id: UUID, card_id: UUID) -> None:
        async with self.transaction() as unit:
            group = await owned_group(unit, actor, group_id)

            group.require_active()

            await unit.groups.delete_member(group.id, card_id)

    async def list_members(
        self, actor: Actor, group_id: UUID, after_id: UUID | None, limit: int
    ) -> list[MemberOverview]:
        require_page_size(limit)

        async with self.transaction() as unit:
            group = await owned_group(unit, actor, group_id, lock=False)
            members = await unit.groups.list_members(group.id, after_id, limit + 1)
            names = await unit.cards.names([member.card_id for member in members])

            return [
                MemberOverview(member, names[member.card_id])
                for member in members
                if member.card_id in names
            ]

    async def list_participations(
        self, actor: Actor, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[Participation]:
        require_page_size(limit)

        async with self.transaction() as unit:
            if (
                actor.role not in {Role.STUDENT, Role.ADULT}
                or await unit.cards.find_accessible(card_id, actor) is None
            ):
                raise GroupError("student_card_not_found")

            return await unit.groups.participations(card_id, after_id, limit + 1)

    async def get_participation(self, actor: Actor, card_id: UUID, group_id: UUID) -> Participation:
        async with self.transaction() as unit:
            if (
                actor.role not in {Role.STUDENT, Role.ADULT}
                or await unit.cards.find_accessible(card_id, actor) is None
            ):
                raise GroupError("student_card_not_found")

            result = await unit.groups.find_participation(card_id, group_id)

            if result is None:
                raise GroupError("group_not_found")

            return result
