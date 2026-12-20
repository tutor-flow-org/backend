"""Доступ преподавателя к вручную отмеченным оплатам."""

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime, BaseModel, Field

from tutorflow.http.request import RequestAccess, require_json
from tutorflow.modules.identity import Actor
from tutorflow.modules.scheduling.application.lesson_contracts import PaymentEntryDraft
from tutorflow.modules.scheduling.application.lesson_service import LessonServices
from tutorflow.modules.scheduling.domain.exceptions import LessonError
from tutorflow.modules.scheduling.domain.values import LessonPayment, LessonReceivable
from tutorflow.modules.scheduling.presentation.http.lesson_schemas import Price


class LessonPaymentView(BaseModel):
    id: UUID
    lesson_id: UUID
    card_id: UUID
    participant_name: str
    starts_at: datetime
    received: Price
    received_on: date | None
    lesson_title: str | None
    revision: int

    @classmethod
    def from_payment(cls, payment: LessonPayment) -> Self:
        return cls(
            id=payment.id,
            lesson_id=payment.lesson_id,
            card_id=payment.card_id,
            participant_name=payment.participant_name,
            starts_at=payment.starts_at.astimezone(UTC),
            received=Price(amount=payment.received.amount),
            received_on=payment.received_on,
            lesson_title=payment.lesson_title,
            revision=payment.revision,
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


class PaymentMonthView(BaseModel):
    month: str
    received: Decimal
    payments: int
    lessons: int


class PaymentEntryInput(Price):
    expected_balance: Annotated[Decimal | None, Field(ge=0, max_digits=12, decimal_places=2)] = None
    received_on: date | None
    expected_revision: Annotated[int | None, Field(ge=1)] = None

    def to_draft(self) -> PaymentEntryDraft:
        return PaymentEntryDraft(
            self.to_price(), self.received_on, self.expected_revision, self.expected_balance
        )


class LessonReceivableView(BaseModel):
    lesson_id: UUID
    card_id: UUID
    participant_name: str
    lesson_title: str | None
    starts_at: datetime
    charged: Decimal
    received: Decimal
    balance: Decimal

    @classmethod
    def from_receivable(cls, row: LessonReceivable) -> Self:
        return cls(
            lesson_id=row.lesson_id,
            card_id=row.card_id,
            participant_name=row.participant_name,
            lesson_title=row.lesson_title,
            starts_at=row.starts_at,
            charged=row.charged.amount,
            received=row.received,
            balance=row.balance,
        )


class ReceivableCursor(BaseModel):
    starts_at: datetime
    lesson_id: UUID
    card_id: UUID


class ReceivablePage(BaseModel):
    items: list[LessonReceivableView]
    next_after: ReceivableCursor | None


class UnpaidLessonCount(BaseModel):
    count: int


def payments_router(
    get_services: Callable[[Request], Awaitable[LessonServices]], teacher: RequestAccess[Actor]
) -> APIRouter:
    router = APIRouter(tags=["Оплаты занятий"])


    @router.get("/lesson-receivables")
    async def receivables(
        actor: Annotated[Actor, Depends(teacher.read)],
        services: Annotated[LessonServices, Depends(get_services)],
        after_start: AwareDatetime | None = None,
        after_lesson_id: UUID | None = None,
        after_card_id: UUID | None = None,
        limit: Annotated[int | None, Query(ge=1)] = None,
    ) -> ReceivablePage:
        after = None

        if after_start is not None and after_lesson_id is not None and after_card_id is not None:
            after = (after_start, after_lesson_id, after_card_id)
        elif any(value is not None for value in (after_start, after_lesson_id, after_card_id)):
            raise LessonError("invalid_lesson_cursor")

        size = services.policy.page_size(limit)
        rows = await services.payments.outstanding(actor, after, size)
        items = [LessonReceivableView.from_receivable(row) for row in rows[:size]]
        next_after = None

        if len(rows) > size:
            last = items[-1]
            next_after = ReceivableCursor(
                starts_at=last.starts_at, lesson_id=last.lesson_id, card_id=last.card_id
            )

        return ReceivablePage(items=items, next_after=next_after)


    @router.get("/lesson-receivables/count")
    async def unpaid_lesson_count(
        actor: Annotated[Actor, Depends(teacher.read)],
        services: Annotated[LessonServices, Depends(get_services)],
    ) -> UnpaidLessonCount:
        return UnpaidLessonCount(count=await services.payments.unpaid_lesson_count(actor))


    @router.get("/lessons/{lesson_id}/balances")
    async def lesson_balances(
        lesson_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        services: Annotated[LessonServices, Depends(get_services)],
    ) -> list[LessonReceivableView]:
        return [
            LessonReceivableView.from_receivable(row)
            for row in await services.payments.lesson_balances(actor, lesson_id)
        ]


    @router.get("/lesson-payment-months")
    async def months(
        actor: Annotated[Actor, Depends(teacher.read)],
        services: Annotated[LessonServices, Depends(get_services)],
    ) -> list[PaymentMonthView]:
        return [
            PaymentMonthView.model_validate(row, from_attributes=True)
            for row in await services.payments.payment_months(actor)
        ]


    @router.get("/lesson-payment-history")
    async def history(
        actor: Annotated[Actor, Depends(teacher.read)],
        services: Annotated[LessonServices, Depends(get_services)],
        from_: Annotated[date, Query(alias="from")],
        to: date,
        after_id: UUID | None = None,
        limit: Annotated[int | None, Query(ge=1)] = None,
    ) -> LessonPaymentPage:
        size = services.policy.page_size(limit)

        return LessonPaymentPage.from_payments(
            await services.payments.history(actor, from_, to, after_id, size), size
        )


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


    @router.put("/lessons/{lesson_id}/payments/{card_id}/entries/{payment_id}")
    async def record_entry(
        lesson_id: UUID,
        card_id: UUID,
        payment_id: UUID,
        command: PaymentEntryInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        services: Annotated[LessonServices, Depends(get_services)],
    ) -> LessonPaymentView:
        require_json(request)

        return LessonPaymentView.from_payment(
            await services.payments.record_entry(
                actor, lesson_id, card_id, payment_id, command.to_draft()
            )
        )


    @router.delete("/lessons/{lesson_id}/payments/{card_id}/entries/{payment_id}", status_code=204)
    async def remove_entry(
        lesson_id: UUID,
        card_id: UUID,
        payment_id: UUID,
        expected_revision: Annotated[int, Query(ge=1)],
        actor: Annotated[Actor, Depends(teacher.write)],
        services: Annotated[LessonServices, Depends(get_services)],
    ) -> None:
        await services.payments.remove_entry(
            actor, lesson_id, card_id, payment_id, expected_revision
        )


    return router
