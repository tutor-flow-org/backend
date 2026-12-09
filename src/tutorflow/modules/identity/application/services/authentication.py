"""Сервис входа по контакту и паролю."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from tutorflow.modules.identity.application.contracts import ContactInput, SignedIn
from tutorflow.modules.identity.application.ports import (
    ContactNormalizer,
    IdentityUnitOfWork,
    Passwords,
)
from tutorflow.modules.identity.application.services.rate_limits import RateLimitService
from tutorflow.modules.identity.application.services.sessions import SessionService
from tutorflow.modules.identity.domain.exceptions import IdentityError
from tutorflow.modules.identity.domain.policies import IdentityPolicy, validate_password
from tutorflow.modules.identity.domain.values import Contact, ContactKind, Role


MAX_CREDENTIAL_VERIFICATIONS = 2


class AuthenticationService:
    def __init__(
        self,
        persistence: IdentityUnitOfWork,
        passwords: Passwords,
        sessions: SessionService,
        rate_limits: RateLimitService,
        policy: IdentityPolicy,
        clock: Callable[[], datetime],
        dummy_hash: str,
        *,
        contacts: ContactNormalizer,
    ) -> None:
        self.persistence = persistence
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
            async with self.persistence.transaction() as repository:
                account = await repository.find_account_by_contact(normalized)

            digest = account.password_hash if account else self.dummy_hash

            if not await self.passwords.verify(digest, password) or account is None:
                raise IdentityError("invalid_credentials")

            replacement = None

            if self.passwords.needs_rehash(digest):
                replacement = await self.passwords.hash(password)

            async with self.persistence.transaction() as repository:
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

        async with self.persistence.transaction() as repository:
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
