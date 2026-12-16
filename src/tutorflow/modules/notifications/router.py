"""Проверка роли и чтение уведомлений кабинета."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from tutorflow.modules.identity import Actor, Role
from tutorflow.modules.notifications.service import Notification, NotificationFeed


def notifications_router(
    get_feed: Callable[[Request], Awaitable[NotificationFeed]],
    read_actor: Callable[[Request, Role], Awaitable[Actor]],
) -> APIRouter:
    router = APIRouter()


    @router.get("/me/notifications")
    async def inbox(
        role: Role,
        request: Request,
        response: Response,
        feed: Annotated[NotificationFeed, Depends(get_feed)],
    ) -> list[Notification]:
        response.headers["Cache-Control"] = "private, no-store"

        return await feed.list(await read_actor(request, role))


    return router
