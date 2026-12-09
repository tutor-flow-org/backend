"""Общие интеграционные проекции доступа к карточкам Students."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tutorflow.modules.identity import Actor
from tutorflow.modules.students import CardReference
from tutorflow.modules.students.models import ConnectionModel, StudentCardModel
from tutorflow.modules.students.repository import (
    StudentRepository,
)


class PostgresCardAccess:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.students = StudentRepository(db)

    async def find_owned(
        self, card_id: UUID, teacher_id: UUID, *, lock: bool
    ) -> CardReference | None:
        card = await self.students.find_card(card_id, teacher_id, lock=lock)

        return CardReference(card.id, card.teacher_id, card.name, card.archived) if card else None

    async def find_owned_many(
        self, card_ids: tuple[UUID, ...], teacher_id: UUID, *, lock: bool
    ) -> dict[UUID, CardReference]:
        if not card_ids:
            return {}

        query = (
            select(
                StudentCardModel.id,
                StudentCardModel.teacher_id,
                StudentCardModel.name,
                StudentCardModel.archived,
            )
            .where(StudentCardModel.id.in_(card_ids), StudentCardModel.teacher_id == teacher_id)
            .order_by(StudentCardModel.id)
        )

        if lock:
            query = query.with_for_update()

        return {
            card_id: CardReference(card_id, owner, name, archived)
            for card_id, owner, name, archived in await self.db.execute(query)
        }

    async def find_accessible(
        self, card_id: UUID, actor: Actor, *, include_archived: bool = False
    ) -> CardReference | None:
        row = await self.db.scalar(
            select(StudentCardModel)
            .join(ConnectionModel, ConnectionModel.card_id == StudentCardModel.id)
            .where(
                StudentCardModel.id == card_id,
                ConnectionModel.account_id == actor.account_id,
                ConnectionModel.role == actor.role,
            )
        )

        if row is None or row.archived and not include_archived:
            return None

        return CardReference(row.id, row.teacher_id, row.name, row.archived)

    async def names(self, card_ids: list[UUID]) -> dict[UUID, str]:
        if not card_ids:
            return {}

        rows = await self.db.execute(
            select(StudentCardModel.id, StudentCardModel.name).where(
                StudentCardModel.id.in_(card_ids)
            )
        )

        return {card_id: name for card_id, name in rows}
