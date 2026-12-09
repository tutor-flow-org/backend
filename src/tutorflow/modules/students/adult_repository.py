"""PostgreSQL-хранилище ограниченного доступа взрослых к карточкам."""

from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .contracts import AdultLearningProfile, StudentCardSummary
from .domain import MAX_ADULT_CONNECTIONS, Connection, Invitation, Money, StudentCard, StudentError
from .models import AdultInvitationModel, ConnectionModel, LearningProfileModel, StudentCardModel
from .repository import card_value


def invitation_value(row: AdultInvitationModel) -> Invitation:
    return Invitation(
        row.id, row.card_id, row.token_digest, row.created_at, row.expires_at, row.welcome, None
    )


def connection_value(row: ConnectionModel) -> Connection:
    return Connection(row.card_id, row.teacher_id, row.account_id)


class AdultRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def available_slot(
        self, model: type[ConnectionModel] | type[AdultInvitationModel], card_id: UUID
    ) -> int:
        occupied = set(await self.db.scalars(select(model.slot).where(model.card_id == card_id)))
        slot = next(
            (value for value in range(1, MAX_ADULT_CONNECTIONS + 1) if value not in occupied), None
        )

        if slot is None:
            raise StudentError("adult_limit_reached")

        return slot

    async def count_connections(self, card_id: UUID) -> int:
        return (
            await self.db.scalar(
                select(func.count())
                .select_from(ConnectionModel)
                .where(ConnectionModel.card_id == card_id, ConnectionModel.role == "adult")
            )
        ) or 0

    async def add_connection(self, connection: Connection) -> None:
        slot = await self.available_slot(ConnectionModel, connection.card_id)

        self.db.add(
            ConnectionModel(
                card_id=connection.card_id,
                teacher_id=connection.teacher_id,
                account_id=connection.account_id,
                slot=slot,
                role="adult",
            )
        )
        await self.db.flush()

    async def find_connection(self, card_id: UUID, account_id: UUID) -> Connection | None:
        row = await self.db.scalar(
            select(ConnectionModel).where(
                ConnectionModel.card_id == card_id,
                ConnectionModel.account_id == account_id,
                ConnectionModel.role == "adult",
            )
        )

        return connection_value(row) if row else None

    async def list_connections(self, card_id: UUID) -> list[Connection]:
        rows = await self.db.scalars(
            select(ConnectionModel)
            .where(ConnectionModel.card_id == card_id, ConnectionModel.role == "adult")
            .order_by(ConnectionModel.account_id)
        )

        return [connection_value(row) for row in rows]

    async def find_card_for_update(self, card_id: UUID, account_id: UUID) -> StudentCard | None:
        row = await self.db.scalar(
            select(StudentCardModel)
            .join(ConnectionModel, ConnectionModel.card_id == StudentCardModel.id)
            .where(
                StudentCardModel.id == card_id,
                ConnectionModel.account_id == account_id,
                ConnectionModel.role == "adult",
            )
            .with_for_update(of=StudentCardModel)
        )

        return card_value(row) if row else None

    async def delete_connection(self, card_id: UUID, account_id: UUID) -> bool:
        statement = (
            delete(ConnectionModel)
            .where(
                ConnectionModel.card_id == card_id,
                ConnectionModel.account_id == account_id,
                ConnectionModel.role == "adult",
            )
            .returning(ConnectionModel.card_id)
        )

        return await self.db.scalar(statement) is not None

    async def list_student_cards(
        self, account_id: UUID, after_id: UUID | None, limit: int
    ) -> list[StudentCardSummary]:
        query = (
            select(
                StudentCardModel.id,
                StudentCardModel.teacher_id,
                StudentCardModel.name,
                StudentCardModel.archived,
            )
            .join(ConnectionModel, ConnectionModel.card_id == StudentCardModel.id)
            .where(ConnectionModel.account_id == account_id, ConnectionModel.role == "adult")
        )

        if after_id is not None:
            query = query.where(StudentCardModel.id > after_id)

        rows = await self.db.execute(query.order_by(StudentCardModel.id).limit(limit))

        return [StudentCardSummary(row.id, row.teacher_id, row.name, row.archived) for row in rows]

    async def list_learning_profiles(
        self, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[AdultLearningProfile]:
        query = select(
            LearningProfileModel.id,
            LearningProfileModel.subject,
            LearningProfileModel.amount,
            LearningProfileModel.currency,
        ).where(LearningProfileModel.card_id == card_id)

        if after_id is not None:
            query = query.where(LearningProfileModel.id > after_id)

        rows = await self.db.execute(query.order_by(LearningProfileModel.id).limit(limit))

        return [
            AdultLearningProfile(row.id, row.subject, Money(row.amount, row.currency))
            for row in rows
        ]

    async def purge_expired_invitations(self, card_id: UUID) -> None:
        await self.db.execute(
            delete(AdultInvitationModel).where(
                AdultInvitationModel.card_id == card_id,
                AdultInvitationModel.expires_at <= func.clock_timestamp(),
            )
        )

    async def list_invitations(self, card_id: UUID) -> list[Invitation]:
        rows = await self.db.scalars(
            select(AdultInvitationModel)
            .where(
                AdultInvitationModel.card_id == card_id,
                AdultInvitationModel.expires_at > func.clock_timestamp(),
            )
            .order_by(AdultInvitationModel.id)
        )

        return [invitation_value(row) for row in rows]

    async def save_invitation(self, invitation: Invitation) -> None:
        slot = await self.available_slot(AdultInvitationModel, invitation.card_id)

        self.db.add(
            AdultInvitationModel(
                id=invitation.id,
                card_id=invitation.card_id,
                slot=slot,
                token_digest=invitation.token_digest,
                created_at=invitation.created_at,
                expires_at=invitation.expires_at,
                welcome=invitation.welcome,
            )
        )
        await self.db.flush()

    async def find_invitation(self, digest: str) -> Invitation | None:
        row = await self.db.scalar(
            select(AdultInvitationModel)
            .where(AdultInvitationModel.token_digest == digest)
            .execution_options(populate_existing=True)
        )

        return invitation_value(row) if row else None

    async def find_card_invitation(self, card_id: UUID, invitation_id: UUID) -> Invitation | None:
        row = await self.db.scalar(
            select(AdultInvitationModel).where(
                AdultInvitationModel.id == invitation_id, AdultInvitationModel.card_id == card_id
            )
        )

        return invitation_value(row) if row else None

    async def revoke_invitation(self, card_id: UUID, invitation_id: UUID) -> None:
        await self.db.execute(
            delete(AdultInvitationModel).where(
                AdultInvitationModel.card_id == card_id, AdultInvitationModel.id == invitation_id
            )
        )

    async def revoke_invitations(self, card_id: UUID) -> None:
        await self.db.execute(
            delete(AdultInvitationModel).where(AdultInvitationModel.card_id == card_id)
        )

    async def consume_invitation(self, invitation_id: UUID) -> bool:
        statement = (
            delete(AdultInvitationModel)
            .where(
                AdultInvitationModel.id == invitation_id,
                AdultInvitationModel.expires_at > func.clock_timestamp(),
            )
            .returning(AdultInvitationModel.id)
        )

        return await self.db.scalar(statement) is not None
