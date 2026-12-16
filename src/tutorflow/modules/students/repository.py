"""Операции PostgreSQL над агрегатом карточки и его связями."""

from dataclasses import asdict
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tutorflow.modules.identity import Role

from .contracts import CardDetails
from .domain import (
    SCHEDULING_RESPONSIBILITY,
    Connection,
    Invitation,
    LearningProfile,
    Money,
    Responsibility,
    StudentCard,
    StudentError,
)
from .models import (
    CardResponsibilityModel,
    ConnectionModel,
    InvitationModel,
    LearningProfileModel,
    StudentCardModel,
)


def card_value(row: StudentCardModel) -> StudentCard:
    return StudentCard(row.id, row.teacher_id, row.name, row.notes, row.archived)


def profile_value(row: LearningProfileModel) -> LearningProfile:
    return LearningProfile(
        row.id,
        row.card_id,
        Money(row.amount, row.currency),
        row.subject,
        row.level,
        row.goal,
        row.duration,
        row.description,
    )


def connection_value(row: ConnectionModel | None) -> Connection | None:
    return Connection(row.card_id, row.teacher_id, row.account_id) if row else None


class StudentRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def add_card(self, card: StudentCard) -> None:
        self.db.add(
            StudentCardModel(
                id=card.id,
                teacher_id=card.teacher_id,
                name=card.name,
                notes=card.notes,
                archived=card.archived,
            )
        )

        await self.db.flush()

    async def find_card(
        self, card_id: UUID, teacher_id: UUID | None = None, *, lock: bool = False
    ) -> StudentCard | None:
        query = select(StudentCardModel).where(StudentCardModel.id == card_id)

        if teacher_id is not None:
            query = query.where(StudentCardModel.teacher_id == teacher_id)

        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)

        row = await self.db.scalar(query)

        return card_value(row) if row else None

    async def find_student_card(self, card_id: UUID, account_id: UUID) -> StudentCard | None:
        query = (
            select(StudentCardModel)
            .join(ConnectionModel, ConnectionModel.card_id == StudentCardModel.id)
            .where(
                StudentCardModel.id == card_id,
                ConnectionModel.account_id == account_id,
                ConnectionModel.role == "student",
            )
            .with_for_update(of=StudentCardModel)
        )
        row = await self.db.scalar(query)

        return card_value(row) if row else None

    async def save_card(self, card: StudentCard) -> None:
        await self.db.execute(
            update(StudentCardModel)
            .where(StudentCardModel.id == card.id)
            .values(name=card.name, notes=card.notes, archived=card.archived)
        )

    async def delete_card(self, card_id: UUID) -> None:
        await self.db.execute(delete(StudentCardModel).where(StudentCardModel.id == card_id))

    async def list_cards(
        self, teacher_id: UUID, include_archived: bool, after_id: UUID | None, limit: int
    ) -> list[CardDetails]:
        query = (
            select(StudentCardModel, ConnectionModel.account_id)
            .outerjoin(
                ConnectionModel,
                and_(
                    ConnectionModel.card_id == StudentCardModel.id,
                    ConnectionModel.role == "student",
                ),
            )
            .where(StudentCardModel.teacher_id == teacher_id)
        )

        if not include_archived:
            query = query.where(StudentCardModel.archived.is_(False))

        if after_id is not None:
            query = query.where(StudentCardModel.id > after_id)

        rows = await self.db.execute(query.order_by(StudentCardModel.id).limit(limit))

        return [CardDetails(card_value(card), account_id) for card, account_id in rows]

    async def save_profile(self, profile: LearningProfile) -> None:
        values = {
            name: getattr(profile, name)
            for name in ("subject", "level", "goal", "duration", "description")
        }

        values.update(amount=profile.price.amount, currency=profile.price.currency)

        statement = insert(LearningProfileModel).values(
            id=profile.id, card_id=profile.card_id, **values
        )

        result = await self.db.scalar(
            statement.on_conflict_do_update(
                index_elements=[LearningProfileModel.id],
                set_=values,
                where=LearningProfileModel.card_id == profile.card_id,
            ).returning(LearningProfileModel.id)
        )

        if result is None:
            raise StudentError("student_profile_not_found")

    async def find_profile(self, card_id: UUID, profile_id: UUID) -> LearningProfile | None:
        row = await self.db.scalar(
            select(LearningProfileModel).where(
                LearningProfileModel.id == profile_id, LearningProfileModel.card_id == card_id
            )
        )

        return profile_value(row) if row else None

    async def list_profiles(
        self, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[LearningProfile]:
        query = select(LearningProfileModel).where(LearningProfileModel.card_id == card_id)

        if after_id is not None:
            query = query.where(LearningProfileModel.id > after_id)

        rows = await self.db.scalars(query.order_by(LearningProfileModel.id).limit(limit))

        return [profile_value(row) for row in rows]

    async def delete_profile(self, card_id: UUID, profile_id: UUID) -> bool:
        statement = (
            delete(LearningProfileModel)
            .where(LearningProfileModel.id == profile_id, LearningProfileModel.card_id == card_id)
            .returning(LearningProfileModel.id)
        )

        return await self.db.scalar(statement) is not None

    async def save_invitation(self, invitation: Invitation) -> None:
        values = {
            name: getattr(invitation, name)
            for name in ("id", "token_digest", "created_at", "expires_at", "welcome", "consumed_at")
        }
        statement = insert(InvitationModel).values(card_id=invitation.card_id, **values)

        await self.db.execute(
            statement.on_conflict_do_update(index_elements=[InvitationModel.card_id], set_=values)
        )

    async def find_invitation(self, digest: str) -> Invitation | None:
        row = await self.db.scalar(
            select(InvitationModel)
            .where(InvitationModel.token_digest == digest)
            .execution_options(populate_existing=True)
        )

        return (
            Invitation(
                row.id,
                row.card_id,
                row.token_digest,
                row.created_at,
                row.expires_at,
                row.welcome,
                row.consumed_at,
            )
            if row
            else None
        )

    async def revoke_invitation(self, card_id: UUID) -> None:
        await self.db.execute(delete(InvitationModel).where(InvitationModel.card_id == card_id))

    async def consume_invitation(self, invitation_id: UUID, now: datetime) -> bool:
        statement = (
            update(InvitationModel)
            .where(
                InvitationModel.id == invitation_id,
                InvitationModel.consumed_at.is_(None),
                InvitationModel.expires_at > func.clock_timestamp(),
            )
            .values(consumed_at=now)
            .returning(InvitationModel.id)
        )

        return await self.db.scalar(statement) is not None

    async def find_connection(self, card_id: UUID) -> Connection | None:
        return connection_value(
            await self.db.scalar(
                select(ConnectionModel).where(
                    ConnectionModel.card_id == card_id, ConnectionModel.role == "student"
                )
            )
        )

    async def find_teacher_connection(
        self, teacher_id: UUID, account_id: UUID
    ) -> Connection | None:
        return connection_value(
            await self.db.scalar(
                select(ConnectionModel).where(
                    ConnectionModel.teacher_id == teacher_id,
                    ConnectionModel.account_id == account_id,
                    ConnectionModel.role == "student",
                )
            )
        )

    async def add_connection(self, connection: Connection) -> None:
        self.db.add(
            ConnectionModel(
                card_id=connection.card_id,
                teacher_id=connection.teacher_id,
                account_id=connection.account_id,
                role="student",
                slot=0,
            )
        )

        await self.db.flush()

    async def delete_connection(self, card_id: UUID) -> None:
        await self.db.execute(
            delete(ConnectionModel).where(
                ConnectionModel.card_id == card_id, ConnectionModel.role == "student"
            )
        )

    async def list_connections(
        self, account_id: UUID, after_id: UUID | None, limit: int
    ) -> list[tuple[Connection, bool]]:
        query = (
            select(ConnectionModel, StudentCardModel.archived)
            .join(StudentCardModel, StudentCardModel.id == ConnectionModel.card_id)
            .where(ConnectionModel.account_id == account_id, ConnectionModel.role == "student")
        )

        if after_id is not None:
            query = query.where(ConnectionModel.card_id > after_id)

        rows = await self.db.execute(query.order_by(ConnectionModel.card_id).limit(limit))

        return [
            (Connection(row.card_id, row.teacher_id, row.account_id), archived)
            for row, archived in rows
        ]

    async def count_participants(self, card_id: UUID) -> int:
        return (
            await self.db.scalar(
                select(func.count())
                .select_from(ConnectionModel)
                .where(ConnectionModel.card_id == card_id)
            )
        ) or 0

    async def find_participant_role(self, card_id: UUID, account_id: UUID) -> Role | None:
        role = await self.db.scalar(
            select(ConnectionModel.role).where(
                ConnectionModel.card_id == card_id, ConnectionModel.account_id == account_id
            )
        )

        return Role(role) if role else None

    async def scheduling_responsibilities(
        self, account_id: UUID, card_ids: list[UUID]
    ) -> set[UUID]:
        if not card_ids:
            return set()

        return set(
            await self.db.scalars(
                select(CardResponsibilityModel.card_id).where(
                    CardResponsibilityModel.card_id.in_(card_ids),
                    CardResponsibilityModel.category == SCHEDULING_RESPONSIBILITY,
                    CardResponsibilityModel.account_id == account_id,
                )
            )
        )

    async def find_responsibility(self, card_id: UUID) -> Responsibility | None:
        row = await self.db.get(CardResponsibilityModel, (card_id, SCHEDULING_RESPONSIBILITY))

        return (
            Responsibility(row.card_id, row.account_id, row.assigned_at, row.category)
            if row
            else None
        )

    async def add_initial_responsibility(self, assignment: Responsibility) -> None:
        await self.db.execute(
            insert(CardResponsibilityModel)
            .values(**asdict(assignment))
            .on_conflict_do_nothing(
                index_elements=[CardResponsibilityModel.card_id, CardResponsibilityModel.category]
            )
        )

    async def set_responsibility(self, assignment: Responsibility) -> None:
        statement = insert(CardResponsibilityModel).values(**asdict(assignment))

        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[CardResponsibilityModel.card_id, CardResponsibilityModel.category],
                set_={"account_id": assignment.account_id, "assigned_at": assignment.assigned_at},
            )
        )
