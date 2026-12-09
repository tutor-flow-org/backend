"""Сборка сервисов групп."""

from sqlalchemy.ext.asyncio import AsyncEngine

from tutorflow.integrations.groups import PostgresGroupsUnitOfWork
from tutorflow.modules.groups.application.services.collection import GroupServices
from tutorflow.modules.groups.application.services.groups import GroupService
from tutorflow.modules.groups.application.services.memberships import MembershipService
from tutorflow.modules.groups.application.services.participation import ParticipationService


def build_groups(engine: AsyncEngine) -> GroupServices:
    groups_persistence = PostgresGroupsUnitOfWork(engine)
    groups = GroupServices(
        GroupService(groups_persistence),
        MembershipService(groups_persistence),
        ParticipationService(groups_persistence),
    )

    return groups
