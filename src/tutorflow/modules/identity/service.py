"""Сессии, аутентификация, профиль, роли и прикладные порты Identity."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from . import ChildManagement, PublicProfile
from .domain import (
    Account,
    AttemptLimit,
    Contact,
    ContactInput,
    ContactKind,
    IdentityError,
    IdentityPolicy,
    ProfileChange,
    Registration,
    RegistrationDelivery,
    Role,
    Session,
    SignedIn,
    validate_password,
)


class IdentityStore(Protocol):
    async def find_public_profile(self, account_id: UUID) -> PublicProfile | None: ...

    async def list_public_profiles(self, account_ids: list[UUID]) -> list[PublicProfile]: ...

    async def find_public_profile_for_update(
        self, account_id: UUID, role: Role | None = None
    ) -> PublicProfile | None: ...

    async def find_account_for_update(self, account_id: UUID) -> Account | None: ...

    async def find_account_by_contact(self, contact: Contact) -> Account | None: ...

    async def find_account_id_by_contact(self, contact: Contact) -> UUID | None: ...

    async def add_account(self, account: Account) -> bool: ...

    async def add_role(self, account_id: UUID, role: Role, now: datetime) -> None: ...

    async def update_password_hash(self, account_id: UUID, digest: str) -> None: ...

    async def find_child_management(self, child_id: UUID) -> ChildManagement | None: ...

    async def list_managed_children(self, manager_id: UUID) -> list[ChildManagement]: ...

    async def update_child_management(
        self, child_id: UUID, manager_id: UUID | None, pending_manager_id: UUID | None
    ) -> None: ...

    async def remove_account_sessions(self, account_id: UUID) -> None: ...

    async def save_registration(
        self,
        registration: Registration,
        cooldown_before: datetime,
        *,
        delivery_enabled: bool = True,
    ) -> UUID: ...

    async def claim_registration_delivery(
        self, challenge_id: UUID | None, now: datetime, retry_delay: timedelta, max_attempts: int
    ) -> RegistrationDelivery | None: ...

    async def mark_registration_delivered(self, delivery: RegistrationDelivery) -> None: ...

    async def find_registration_for_update(self, registration_id: UUID) -> Registration | None: ...

    async def save_attempts(self, registration: Registration) -> None: ...

    async def remove_registration(self, registration_id: UUID) -> None: ...

    async def consume_rate_window(
        self, key: str, limit: int, now: datetime, reset_at: datetime
    ) -> bool: ...

    async def add_session(self, session: Session) -> None: ...

    async def remove_session(self, digest: str) -> None: ...

    async def find_account_by_session(self, digest: str, now: datetime) -> Account | None: ...

    async def update_profile(
        self, account_id: UUID, changes: dict[str, str | None]
    ) -> Account | None: ...


type IdentityTransaction = Callable[[], AbstractAsyncContextManager[IdentityStore]]


class Passwords(Protocol):
    def needs_rehash(self, digest: str) -> bool: ...

    async def hash(self, password: str) -> str: ...

    async def verify(self, digest: str, password: str) -> bool: ...


class CodeDelivery(Protocol):
    async def send(self, contact: Contact, code: str) -> None: ...


class DeliveryUnavailable(Exception):
    pass


class IdentityTokens(Protocol):
    def digest(self, purpose: str, *parts: str) -> str: ...

    def registration_code(self, challenge_id: UUID) -> str: ...

    def registration_digest(self, challenge_id: UUID, code: str) -> str: ...

    def new_session_token(self) -> str: ...

    def session_digest(self, token: str) -> str: ...

    def csrf_token(self, token: str) -> str: ...

    def matches_csrf(self, token: str, supplied: str) -> bool: ...


class ContactNormalizer(Protocol):
    def normalize(self, contact: ContactInput) -> Contact: ...


class RateLimitService:
    def __init__(self, transaction: IdentityTransaction, security: IdentityTokens) -> None:
        self.transaction = transaction
        self.security = security

    async def check(self, purpose: str, subject: str, rule: AttemptLimit, now: datetime) -> None:
        key = self.security.digest("rate", purpose, subject)

        async with self.transaction() as repository:
            if not await repository.consume_rate_window(key, rule.attempts, now, now + rule.period):
                raise IdentityError("rate_limited")


class SessionService:
    def __init__(
        self,
        transaction: IdentityTransaction,
        security: IdentityTokens,
        policy: IdentityPolicy,
        clock: Callable[[], datetime],
    ) -> None:
        self.transaction = transaction
        self.security = security
        self.policy = policy
        self.clock = clock

    async def create(
        self,
        repository: IdentityStore,
        account: Account,
        previous_token: str | None,
        now: datetime,
    ) -> SignedIn:
        if previous_token:
            await repository.remove_session(self.security.session_digest(previous_token))

        token = self.security.new_session_token()

        await repository.add_session(
            Session(
                self.security.session_digest(token), account.id, now + self.policy.session_lifetime
            )
        )

        return SignedIn(account, token, self.security.csrf_token(token))

    async def get_account(self, token: str) -> Account:
        async with self.transaction() as repository:
            return await self.require_account(repository, token)

    async def require_account(self, repository: IdentityStore, token: str) -> Account:
        account = await repository.find_account_by_session(
            self.security.session_digest(token), self.clock()
        )

        if account is None:
            raise IdentityError("authentication_required")

        return account

    async def delete(self, token: str) -> None:
        async with self.transaction() as repository:
            await repository.remove_session(self.security.session_digest(token))

    def csrf_token(self, token: str) -> str:
        return self.security.csrf_token(token)

    def matches_csrf(self, token: str, supplied: str) -> bool:
        return self.security.matches_csrf(token, supplied)


class ProfileService:
    def __init__(self, transaction: IdentityTransaction) -> None:
        self.transaction = transaction

    async def update(self, account_id: UUID, change: ProfileChange) -> Account:
        async with self.transaction() as repository:
            account = await repository.update_profile(account_id, dict(change.fields))

            if account is None:
                raise IdentityError("authentication_required")

            return account


class RoleService:
    def __init__(self, transaction: IdentityTransaction, clock: Callable[[], datetime]) -> None:
        self.transaction = transaction
        self.clock = clock

    async def activate_teacher(self, account_id: UUID) -> Account:
        async with self.transaction() as repository:
            account = await repository.find_account_for_update(account_id)

            if account is None:
                raise IdentityError("authentication_required")

            account.require_role_activation(Role.TEACHER)
            await repository.add_role(account.id, Role.TEACHER, self.clock())

            return replace(account, roles=account.roles | {Role.TEACHER})


MAX_CREDENTIAL_VERIFICATIONS = 2


class AuthenticationService:
    def __init__(
        self,
        transaction: IdentityTransaction,
        passwords: Passwords,
        sessions: SessionService,
        rate_limits: RateLimitService,
        policy: IdentityPolicy,
        clock: Callable[[], datetime],
        dummy_hash: str,
        *,
        contacts: ContactNormalizer,
    ) -> None:
        self.transaction = transaction
        self.passwords = passwords
        self.sessions = sessions
        self.rate_limits = rate_limits
        self.policy = policy
        self.clock = clock
        self.dummy_hash = dummy_hash
        self.contacts = contacts

    async def login(
        self,
        contact: ContactInput,
        password: str,
        ip: str,
        previous_token: str | None,
        *,
        role: Role | None = None,
    ) -> SignedIn:
        validate_password(password, registering=False)

        if contact.kind is ContactKind.CHILD:
            try:
                normalized = Contact(ContactKind.CHILD, str(UUID(contact.value.strip())))
            except ValueError:
                raise IdentityError("invalid_contact") from None
        else:
            normalized = self.contacts.normalize(contact)

        now = self.clock()

        await self.rate_limits.check("login-ip", ip, self.policy.login_ip, now)
        await self.rate_limits.check(
            "login-contact", f"{normalized.kind}:{normalized.value}", self.policy.login_contact, now
        )

        for _ in range(MAX_CREDENTIAL_VERIFICATIONS):
            async with self.transaction() as repository:
                account = await repository.find_account_by_contact(normalized)

            digest = account.password_hash if account else self.dummy_hash

            if not await self.passwords.verify(digest, password) or account is None:
                raise IdentityError("invalid_credentials")

            replacement = None

            if self.passwords.needs_rehash(digest):
                replacement = await self.passwords.hash(password)

            async with self.transaction() as repository:
                current = await repository.find_account_for_update(account.id)

                if current is None:
                    raise IdentityError("invalid_credentials")

                if current.password_hash != digest:
                    continue

                if role is not None:
                    current.require_role(role)

                if replacement is not None:
                    await repository.update_password_hash(current.id, replacement)

                    current = replace(current, password_hash=replacement)

                return await self.sessions.create(repository, current, previous_token, self.clock())

        raise IdentityError("identity_busy")

    async def change_child_password(self, account_id: UUID, password: str, token: str) -> None:
        validate_password(password, registering=True)

        async with self.transaction() as repository:
            account = await repository.find_account_for_update(account_id)

            if account is None:
                raise IdentityError("authentication_required")

            current = await self.sessions.require_account(repository, token)

            if current.id != account_id:
                raise IdentityError("authentication_required")

            account.require_independent_child()

            digest = await self.passwords.hash(password)

            await repository.update_password_hash(account_id, digest)
            await repository.remove_account_sessions(account_id)
