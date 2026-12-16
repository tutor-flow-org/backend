"""Доступ преподавателя к вручную отмеченным оплатам."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime, BaseModel

from tutorflow.http.request import RequestAccess, require_json
from tutorflow.modules.identity import Actor
from tutorflow.modules.scheduling.application.lesson_service import LessonServices
from tutorflow.modules.scheduling.domain.values import LessonPayment
from tutorflow.modules.scheduling.presentation.http.lesson_schemas import Price


class LessonPaymentView(BaseModel):
    id: UUID
    lesson_id: UUID
    card_id: UUID
    participant_name: str
    starts_at: datetime
    received: Price

    @classmethod
    def from_payment(cls, payment: LessonPayment) -> Self:
        return cls(
            id=payment.id,
            lesson_id=payment.lesson_id,
            card_id=payment.card_id,
            participant_name=payment.participant_name,
            starts_at=payment.starts_at,
            received=Price(amount=payment.received.amount),
        )


class LessonPaymentPage(BaseModel):
    items: list[LessonPaymentView]
    next_after: UUID | None

    @classmethod
    def from_payments(cls, rows: list[LessonPayment], limit: int) -> Self:
        return cls(
            items=[LessonPaymentView.from_payment(row) for row in rows[:limit]],
            next_after=rows[limit - 1].id if len(rows) > limit else None,
        )


def payments_router(
    get_services: Callable[[Request], Awaitable[LessonServices]], teacher: RequestAccess[Actor]
) -> APIRouter:
    router = APIRouter(tags=["Оплаты занятий"])


    @router.get("/lesson-payments")
    async def payments(
        actor: Annotated[Actor, Depends(teacher.read)],
        services: Annotated[LessonServices, Depends(get_services)],
        from_: Annotated[AwareDatetime, Query(alias="from")],
        to: AwareDatetime,
        after_id: UUID | None = None,
        limit: Annotated[int | None, Query(ge=1)] = None,
    ) -> LessonPaymentPage:
        size = services.policy.page_size(limit)

        return LessonPaymentPage.from_payments(
            await services.payments.list(actor, from_, to, after_id, size), size
        )


    @router.get("/lessons/{lesson_id}/payments")
    async def lesson_payments(
        lesson_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        services: Annotated[LessonServices, Depends(get_services)],
        after_id: UUID | None = None,
        limit: Annotated[int | None, Query(ge=1)] = None,
    ) -> LessonPaymentPage:
        size = services.policy.page_size(limit)

        return LessonPaymentPage.from_payments(
            await services.payments.for_lesson(actor, lesson_id, after_id, size), size
        )


    @router.put("/lessons/{lesson_id}/payments/{card_id}")
    async def record(
        lesson_id: UUID,
        card_id: UUID,
        command: Price,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        services: Annotated[LessonServices, Depends(get_services)],
    ) -> LessonPaymentView:
        require_json(request)

        return LessonPaymentView.from_payment(
            await services.payments.record(actor, lesson_id, card_id, command.to_price())
        )


    @router.delete("/lessons/{lesson_id}/payments/{card_id}", status_code=204)
    async def remove(
        lesson_id: UUID,
        card_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        services: Annotated[LessonServices, Depends(get_services)],
    ) -> None:
        await services.payments.remove(actor, lesson_id, card_id)


    return router
