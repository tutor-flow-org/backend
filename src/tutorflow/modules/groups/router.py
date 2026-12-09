"""Тонкая HTTP-граница управления группами и условиями участия."""

from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from tutorflow.modules.groups.domain import GroupError
from tutorflow.modules.groups.schemas import (
    Amount,
    GroupCreate,
    GroupPatch,
    GroupView,
    MemberCreate,
    MemberPatch,
    MemberPrice,
    MemberView,
    Page,
    PageSize,
    ParticipationView,
)
from tutorflow.modules.groups.service import DEFAULT_PAGE_SIZE, GroupService
from tutorflow.modules.identity.public import Actor
from tutorflow.shared.presentation.http import RequestAccess, require_json
from tutorflow.shared.presentation.problems import ProblemResponse, problem_response, request_id


def groups_router(
    get_service: Callable[[Request], Awaitable[GroupService]],
    teacher: RequestAccess[Actor],
    student: RequestAccess[Actor],
    adult: RequestAccess[Actor],
) -> APIRouter:
    router = APIRouter(tags=["Группы"])


    @router.post("/groups", status_code=201)
    async def create(
        command: GroupCreate,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> GroupView:
        require_json(request)

        return GroupView.from_overview(await service.create(actor, command.name, command.notes))


    @router.get("/groups")
    async def groups(
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[GroupService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
        include_archived: bool = False,
    ) -> Page[GroupView]:
        rows = await service.list_groups(actor, include_archived, after_id, limit)

        return Page(
            items=[GroupView.from_overview(row) for row in rows[:limit]],
            next_after=rows[limit - 1].group.id if len(rows) > limit else None,
        )


    @router.get("/groups/{group_id}")
    async def group(
        group_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> GroupView:
        return GroupView.from_overview(await service.get(actor, group_id))


    @router.patch("/groups/{group_id}")
    async def update(
        group_id: UUID,
        command: GroupPatch,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> GroupView:
        require_json(request)

        return GroupView.from_overview(
            await service.update(actor, group_id, command.model_dump(exclude_unset=True))
        )


    @router.post("/groups/{group_id}/archive")
    async def archive(
        group_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> GroupView:
        return GroupView.from_overview(await service.archive(actor, group_id, True))


    @router.post("/groups/{group_id}/restore")
    async def restore(
        group_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> GroupView:
        return GroupView.from_overview(await service.archive(actor, group_id, False))


    @router.delete("/groups/{group_id}", status_code=204)
    async def delete(
        group_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> None:
        await service.delete(actor, group_id)


    @router.post("/groups/{group_id}/members", status_code=201)
    async def add_member(
        group_id: UUID,
        command: MemberCreate,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> MemberView:
        require_json(request)

        row = await service.add_member(actor, group_id, command.card_id, command.price.to_price())

        return MemberView(
            card_id=row.member.card_id, name=row.name, price=Amount(amount=row.member.price.amount)
        )


    @router.get("/groups/{group_id}/members")
    async def members(
        group_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[GroupService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
    ) -> Page[MemberView]:
        rows = await service.list_members(actor, group_id, after_id, limit)

        return Page(
            items=[
                MemberView(
                    card_id=row.member.card_id,
                    name=row.name,
                    price=Amount(amount=row.member.price.amount),
                )
                for row in rows[:limit]
            ],
            next_after=rows[limit - 1].member.card_id if len(rows) > limit else None,
        )


    @router.patch("/groups/{group_id}/members/{card_id}")
    async def update_member(
        group_id: UUID,
        card_id: UUID,
        command: MemberPatch,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> MemberPrice:
        require_json(request)

        return MemberPrice.from_member(
            await service.update_member(actor, group_id, card_id, command.price.to_price())
        )


    @router.delete("/groups/{group_id}/members/{card_id}", status_code=204)
    async def remove_member(
        group_id: UUID,
        card_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> None:
        await service.remove_member(actor, group_id, card_id)


    router.include_router(participation_router("/me/teachers", student, get_service))
    router.include_router(participation_router("/me/students", adult, get_service))

    return router


def participation_router(
    prefix: str,
    access: RequestAccess[Actor],
    get_service: Callable[[Request], Awaitable[GroupService]],
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["Собственные группы"])


    @router.get("/{card_id}/groups")
    async def groups(
        card_id: UUID,
        actor: Annotated[Actor, Depends(access.read)],
        service: Annotated[GroupService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
    ) -> Page[ParticipationView]:
        rows = await service.list_participations(actor, card_id, after_id, limit)

        return Page(
            items=[ParticipationView.from_participation(row) for row in rows[:limit]],
            next_after=rows[limit - 1].group_id if len(rows) > limit else None,
        )


    @router.get("/{card_id}/groups/{group_id}")
    async def group(
        card_id: UUID,
        group_id: UUID,
        actor: Annotated[Actor, Depends(access.read)],
        service: Annotated[GroupService, Depends(get_service)],
    ) -> ParticipationView:
        return ParticipationView.from_participation(
            await service.get_participation(actor, card_id, group_id)
        )


    return router


GROUP_STATUSES = {
    "group_not_found": 404,
    "group_member_not_found": 404,
    "group_member_exists": 409,
    "group_archived": 409,
    "invalid_group_data": 422,
    "invalid_group_price": 422,
    "student_card_not_found": 404,
    "student_card_archived": 409,
    "teacher_required": 403,
}


async def group_problem(request: Request, error: Exception) -> ProblemResponse:
    assert isinstance(error, GroupError)

    return problem_response(request_id(request), GROUP_STATUSES[error.code], error.code)
