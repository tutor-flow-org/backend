"""PostgreSQL-запросы и фабрика транзакций Identity."""

from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import case, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.ext.asyncio import AsyncSession as DatabaseSession

from . import ChildManagement, PublicProfile
from .domain import (
    Account,
    Contact,
    ContactKind,
    Profile,
    Registration,
    RegistrationDelivery,
    Role,
    Session,
)
from .models import (
    AccountModel,
    AccountRoleModel,
    LoginSessionModel,
    RateWindowModel,
    RegistrationModel,
)


def to_account(row: AccountModel | None) -> Account | None:
    if row is None:
        return None

    return Account(
        row.id,
        Contact(ContactKind(row.contact_kind), row.contact),
        frozenset(Role(item.role) for item in row.role_assignments),
        row.password_hash,
        row.verified_at,
        Profile(row.display_name, row.timezone),
        row.manager_id,
        row.pending_manager_id if row.manager_id is not None else None,
    )


class IdentityRepository:
    def __init__(self, db: DatabaseSession) -> None:
        self.db = db

    async def find_public_profile(self, account_id: UUID) -> PublicProfile | None:
        profiles = await self.list_public_profiles([account_id])

        return profiles[0] if profiles else None

    async def list_public_profiles(self, account_ids: list[UUID]) -> list[PublicProfile]:
        if not account_ids:
            return []

        rows = await self.db.execute(
            select(AccountModel.id, AccountModel.display_name, AccountModel.timezone).where(
                AccountModel.id.in_(account_ids)
            )
        )

        return [PublicProfile(row.id, row.display_name, row.timezone) for row in rows]

    async def find_public_profile_for_update(
        self, account_id: UUID, role: Role | None = None
    ) -> PublicProfile | None:
        query = select(AccountModel.id, AccountModel.display_name, AccountModel.timezone).where(
            AccountModel.id == account_id
        )

        if role is not None:
            query = query.where(AccountModel.role_assignments.any(AccountRoleModel.role == role))

        row = (await self.db.execute(query.with_for_update())).one_or_none()

        return PublicProfile(row.id, row.display_name, row.timezone) if row else None

    async def find_account_for_update(self, account_id: UUID) -> Account | None:
        row = await self.db.scalar(
            select(AccountModel).where(AccountModel.id == account_id).with_for_update()
        )

        return to_account(row)

    async def find_account_by_contact(self, contact: Contact) -> Account | None:
        return to_account(
            await self.db.scalar(
                select(AccountModel).where(
                    AccountModel.contact_kind == contact.kind, AccountModel.contact == contact.value
                )
            )
        )

    async def find_account_id_by_contact(self, contact: Contact) -> UUID | None:
        return await self.db.scalar(
            select(AccountModel.id).where(
                AccountModel.contact_kind == contact.kind, AccountModel.contact == contact.value
            )
        )

    async def add_account(self, account: Account) -> bool:
        statement = (
            insert(AccountModel)
            .values(
                id=account.id,
                contact_kind=account.contact.kind,
                contact=account.contact.value,
                password_hash=account.password_hash,
                verified_at=account.verified_at,
                manager_id=account.manager_id,
                pending_manager_id=account.pending_manager_id,
            )
            .on_conflict_do_nothing(
                index_elements=[AccountModel.contact_kind, AccountModel.contact]
            )
            .returning(AccountModel.id)
        )

        created = await self.db.scalar(statement) is not None

        if created:
            for role in account.roles:
                await self.add_role(account.id, role, account.verified_at)

        return created

    async def add_role(self, account_id: UUID, role: Role, now: datetime) -> None:
        await self.db.execute(
            insert(AccountRoleModel)
            .values(account_id=account_id, role=role, created_at=now)
            .on_conflict_do_nothing(
                index_elements=[AccountRoleModel.account_id, AccountRoleModel.role]
            )
        )

    async def update_password_hash(self, account_id: UUID, digest: str) -> None:
        await self.db.execute(
            update(AccountModel).where(AccountModel.id == account_id).values(password_hash=digest)
        )

    async def find_child_management(self, child_id: UUID) -> ChildManagement | None:
        row = (
            await self.db.execute(
                select(
                    AccountModel.id, AccountModel.manager_id, AccountModel.pending_manager_id
                ).where(AccountModel.id == child_id, AccountModel.contact_kind == ContactKind.CHILD)
            )
        ).one_or_none()

        if row is None:
            return None

        return ChildManagement(
            row.id, row.manager_id, row.pending_manager_id if row.manager_id is not None else None
        )

    async def list_managed_children(self, manager_id: UUID) -> list[ChildManagement]:
        rows = await self.db.execute(
            select(AccountModel.id, AccountModel.pending_manager_id)
            .where(AccountModel.manager_id == manager_id)
            .order_by(AccountModel.id)
        )

        return [ChildManagement(row.id, manager_id, row.pending_manager_id) for row in rows]

    async def update_child_management(
        self, child_id: UUID, manager_id: UUID | None, pending_manager_id: UUID | None
    ) -> None:
        await self.db.execute(
            update(AccountModel)
            .where(AccountModel.id == child_id)
            .values(manager_id=manager_id, pending_manager_id=pending_manager_id)
        )

    async def remove_account_sessions(self, account_id: UUID) -> None:
        await self.db.execute(
            delete(LoginSessionModel).where(LoginSessionModel.account_id == account_id)
        )

    async def save_registration(
        self,
        registration: Registration,
        cooldown_before: datetime,
        *,
        delivery_enabled: bool = True,
    ) -> UUID:
        values = {
            "id": registration.id,
            "role": registration.role,
            "invitation_id": registration.invitation_id,
            "reset_account_id": registration.reset_account_id,
            "code_digest": registration.code_digest,
            "sent_at": registration.sent_at,
            "expires_at": registration.expires_at,
            "remaining_attempts": registration.remaining_attempts,
            "delivery_due_at": registration.sent_at if delivery_enabled else None,
            "delivery_attempts": 0,
        }
        may_replace = RegistrationModel.sent_at <= cooldown_before
        updates = {
            name: case((may_replace, value), else_=getattr(RegistrationModel, name))
            for name, value in values.items()
        }
        statement = (
            insert(RegistrationModel)
            .values(
                contact_kind=registration.contact.kind,
                contact=registration.contact.value,
                password_reset=registration.password_reset,
                **values,
            )
            .on_conflict_do_update(
                index_elements=[
                    RegistrationModel.contact_kind,
                    RegistrationModel.contact,
                    RegistrationModel.password_reset,
                ],
                set_=updates,
            )
            .returning(RegistrationModel.id)
        )

        return (await self.db.execute(statement)).scalar_one()

    async def claim_registration_delivery(
        self, challenge_id: UUID | None, now: datetime, retry_delay: timedelta, max_attempts: int
    ) -> RegistrationDelivery | None:
        query = (
            select(RegistrationModel)
            .where(
                RegistrationModel.expires_at > now,
                RegistrationModel.delivery_due_at <= now,
                RegistrationModel.delivery_attempts < max_attempts,
                RegistrationModel.remaining_attempts > 0,
            )
            .order_by(RegistrationModel.delivery_due_at, RegistrationModel.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )

        if challenge_id is not None:
            query = query.where(RegistrationModel.id == challenge_id)

        row = await self.db.scalar(query)

        if row is None:
            return None

        row.delivery_attempts += 1
        row.delivery_due_at = now + retry_delay

        return RegistrationDelivery(
            row.id, Contact(ContactKind(row.contact_kind), row.contact), row.delivery_attempts
        )

    async def mark_registration_delivered(self, delivery: RegistrationDelivery) -> None:
        await self.db.execute(
            update(RegistrationModel)
            .where(
                RegistrationModel.id == delivery.challenge_id,
                RegistrationModel.delivery_attempts == delivery.attempt,
            )
            .values(delivery_due_at=None)
        )

    async def find_registration_for_update(self, registration_id: UUID) -> Registration | None:
        row = await self.db.scalar(
            select(RegistrationModel)
            .where(RegistrationModel.id == registration_id)
            .with_for_update()
        )

        if row is None:
            return None

        return Registration(
            row.id,
            Contact(ContactKind(row.contact_kind), row.contact),
            row.code_digest,
            row.sent_at,
            row.expires_at,
            row.remaining_attempts,
            Role(row.role),
            row.invitation_id,
            row.password_reset,
            row.reset_account_id,
        )

    async def save_attempts(self, registration: Registration) -> None:
        await self.db.execute(
            update(RegistrationModel)
            .where(RegistrationModel.id == registration.id)
            .values(remaining_attempts=registration.remaining_attempts)
        )

    async def remove_registration(self, registration_id: UUID) -> None:
        await self.db.execute(
            delete(RegistrationModel).where(RegistrationModel.id == registration_id)
        )

    async def consume_rate_window(
        self, key: str, limit: int, now: datetime, reset_at: datetime
    ) -> bool:
        expired = RateWindowModel.reset_at <= now
        statement = (
            insert(RateWindowModel)
            .values(key=key, attempts=1, reset_at=reset_at)
            .on_conflict_do_update(
                index_elements=[RateWindowModel.key],
                set_={
                    "attempts": case((expired, 1), else_=RateWindowModel.attempts + 1),
                    "reset_at": case((expired, reset_at), else_=RateWindowModel.reset_at),
                },
                where=or_(expired, RateWindowModel.attempts < limit),
            )
            .returning(RateWindowModel.key)
        )

        return await self.db.scalar(statement) is not None

    async def add_session(self, session: Session) -> None:
        self.db.add(
            LoginSessionModel(
                token_digest=session.token_digest,
                account_id=session.account_id,
                expires_at=session.expires_at,
            )
        )

    async def remove_session(self, digest: str) -> None:
        await self.db.execute(
            delete(LoginSessionModel).where(LoginSessionModel.token_digest == digest)
        )

    async def find_account_by_session(self, digest: str, now: datetime) -> Account | None:
        return to_account(
            await self.db.scalar(
                select(AccountModel)
                .join(LoginSessionModel, AccountModel.id == LoginSessionModel.account_id)
                .where(LoginSessionModel.token_digest == digest, LoginSessionModel.expires_at > now)
            )
        )

    async def update_profile(
        self, account_id: UUID, changes: dict[str, str | None]
    ) -> Account | None:
        statement = (
            update(AccountModel)
            .where(AccountModel.id == account_id)
            .values(**changes)
            .returning(AccountModel)
        )

        return to_account(await self.db.scalar(statement))


def identity_transactions(
    engine: AsyncEngine,
) -> Callable[[], AbstractAsyncContextManager[IdentityRepository]]:
    sessions = async_sessionmaker(engine, expire_on_commit=False)


    @asynccontextmanager
    async def transaction() -> AsyncGenerator[IdentityRepository]:
        async with sessions.begin() as db:
            yield IdentityRepository(db)


    return transaction
