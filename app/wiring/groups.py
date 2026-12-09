"""Сборка сервисов групп."""

from sqlalchemy.ext.asyncio import AsyncEngine

from app.integrations.groups import PostgresGroupsUnitOfWork
from app.modules.groups.application.services.collection import GroupServices
from app.modules.groups.application.services.groups import GroupService
from app.modules.groups.application.services.memberships import MembershipService
from app.modules.groups.application.services.participation import ParticipationService


def build_groups(engine: AsyncEngine) -> GroupServices:
    groups_persistence = PostgresGroupsUnitOfWork(engine)
    groups = GroupServices(
        GroupService(groups_persistence),
        MembershipService(groups_persistence),
        ParticipationService(groups_persistence),
    )

    return groups
