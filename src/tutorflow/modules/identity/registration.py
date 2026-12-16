"""Подтверждение контакта и регистрация аккаунтов."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from . import InvitedRegistrationProof
from .domain import (
    Account,
    ContactInput,
    ContactKind,
    IdentityError,
    IdentityPolicy,
    Registration,
    Role,
    SignedIn,
    require_invited_role,
    validate_password,
    validate_registration_code,
)
from .service import (
    CodeDelivery,
    ContactNormalizer,
    DeliveryUnavailable,
    IdentityStore,
    IdentityTokens,
    IdentityTransaction,
    Passwords,
    RateLimitService,
    SessionService,
)


class RegistrationService:
    def __init__(
        self,
        transaction: IdentityTransaction,
        passwords: Passwords,
        delivery: CodeDelivery,
        security: IdentityTokens,
        sessions: SessionService,
        rate_limits: RateLimitService,
        policy: IdentityPolicy,
        clock: Callable[[], datetime],
        *,
        contacts: ContactNormalizer,
    ) -> None:
        self.transaction = transaction
        self.passwords = passwords
        self.delivery = delivery
        self.security = security
        self.sessions = sessions
        self.rate_limits = rate_limits
        self.policy = policy
        self.clock = clock
        self.contacts = contacts

    async def start(self, contact: ContactInput, ip: str) -> UUID:
        return await self._start(contact, ip, None)

    async def start_password_reset(self, contact: ContactInput, ip: str) -> UUID:
        return await self._start(contact, ip, None, password_reset=True)

    async def start_invited(
        self, kind: str, contact: str, invitation_id: UUID, ip: str, *, role: Role
    ) -> UUID:
        require_invited_role(role)

        try:
            value = ContactInput(ContactKind(kind), contact)
        except ValueError:
            raise IdentityError("invalid_contact") from None

        return await self._start(value, ip, invitation_id, role)

    async def _start(
        self,
        contact: ContactInput,
        ip: str,
        invitation_id: UUID | None,
        role: Role = Role.TEACHER,
        *,
        password_reset: bool = False,
    ) -> UUID:
        if contact.kind is ContactKind.CHILD:
            raise IdentityError("invalid_contact")

        normalized = self.contacts.normalize(contact)
        now = self.clock()

        purpose = "password-reset" if password_reset else "register"

        await self.rate_limits.check(f"{purpose}-ip", ip, self.policy.registration_ip, now)
        await self.rate_limits.check(
            f"{purpose}-contact",
            f"{normalized.kind}:{normalized.value}",
            self.policy.registration_contact,
            now,
        )

        challenge_id = uuid4()
        code = self.security.registration_code(challenge_id)

        async with self.transaction() as repository:
            reset_account_id = None

            if password_reset:
                reset_account_id = await repository.find_account_id_by_contact(normalized)
                deliver = reset_account_id is not None
            else:
                deliver = await repository.find_account_by_contact(normalized) is None

            registration = Registration(
                challenge_id,
                normalized,
                self.security.registration_digest(challenge_id, code),
                now,
                now + self.policy.code_lifetime,
                self.policy.code_attempts,
                role,
                invitation_id,
                password_reset,
                reset_account_id,
            )

            stored_id = await repository.save_registration(
                registration, now - self.policy.code_cooldown, delivery_enabled=deliver
            )

            if invitation_id is not None or stored_id != challenge_id:
                stored = await repository.find_registration_for_update(stored_id)

                if stored is None or (
                    stored.role != registration.role or stored.invitation_id != invitation_id
                ):
                    raise IdentityError("identity_busy")

            return stored_id

    async def deliver_pending(self, challenge_id: UUID | None = None) -> bool:
        async with self.transaction() as repository:
            delivery = await repository.claim_registration_delivery(
                challenge_id,
                self.clock(),
                self.policy.delivery_retry_delay,
                self.policy.delivery_attempts,
            )

        if delivery is None:
            return False

        try:
            await self.delivery.send(
                delivery.contact, self.security.registration_code(delivery.challenge_id)
            )
        except DeliveryUnavailable:
            pass
        else:
            async with self.transaction() as repository:
                await repository.mark_registration_delivered(delivery)

        return True

    async def complete(
        self, challenge_id: UUID, code: str, password: str, ip: str, previous_token: str | None
    ) -> SignedIn:
        validate_password(password, registering=True)
        validate_registration_code(code)

        now = self.clock()

        await self.rate_limits.check("confirm-ip", ip, self.policy.confirmation_ip, now)

        async with self.transaction() as repository:
            challenge = await self.verify_code(repository, challenge_id, code)

        if challenge is None:
            raise IdentityError("challenge_invalid")

        password_hash = await self.passwords.hash(password)

        async with self.transaction() as repository:
            challenge = await self.verify_code(repository, challenge_id, code)

            if challenge is not None:
                now = self.clock()
                account = Account(
                    uuid4(), challenge.contact, frozenset({Role.TEACHER}), password_hash, now
                )
                created = await repository.add_account(account)

                await repository.remove_registration(challenge_id)

                if created:
                    if not challenge.is_active(self.clock()):
                        raise IdentityError("challenge_invalid")

                    return await self.sessions.create(
                        repository, account, previous_token, self.clock()
                    )

        raise IdentityError("challenge_invalid")

    async def complete_password_reset(
        self, challenge_id: UUID, code: str, password: str, ip: str
    ) -> None:
        validate_password(password, registering=True)
        validate_registration_code(code)

        await self.rate_limits.check(
            "password-reset-confirm-ip", ip, self.policy.confirmation_ip, self.clock()
        )

        async with self.transaction() as repository:
            challenge = await self.verify_code(repository, challenge_id, code, password_reset=True)

        if challenge is None:
            raise IdentityError("challenge_invalid")

        password_hash = await self.passwords.hash(password)

        async with self.transaction() as repository:
            challenge = await self.verify_code(repository, challenge_id, code, password_reset=True)

            if challenge is not None and challenge.reset_account_id is not None:
                account = await repository.find_account_for_update(challenge.reset_account_id)

                if (
                    account is not None
                    and account.contact == challenge.contact
                    and challenge.is_active(self.clock())
                ):
                    await repository.update_password_hash(account.id, password_hash)
                    await repository.remove_account_sessions(account.id)
                    await repository.remove_registration(challenge.id)

                    return

        raise IdentityError("challenge_invalid")

    async def verify_code(
        self,
        repository: IdentityStore,
        challenge_id: UUID,
        code: str,
        invitation_id: UUID | None = None,
        *,
        role: Role = Role.TEACHER,
        password_reset: bool = False,
    ) -> Registration | None:
        challenge = await repository.find_registration_for_update(challenge_id)

        if challenge is None or not challenge.is_active(self.clock()):
            return None

        if (
            challenge.role is not role
            or challenge.invitation_id != invitation_id
            or challenge.password_reset != password_reset
        ):
            return None

        valid = challenge.matches(self.security.registration_digest(challenge_id, code))

        if valid and (not password_reset or challenge.reset_account_id is not None):
            return challenge

        await repository.save_attempts(challenge.reject_code())

        return None

    async def prepare_invited(
        self,
        challenge_id: UUID,
        code: str,
        password: str,
        invitation_id: UUID,
        ip: str,
        *,
        role: Role,
    ) -> InvitedRegistrationProof:
        require_invited_role(role)

        validate_password(password, registering=True)
        validate_registration_code(code)

        await self.rate_limits.check("confirm-ip", ip, self.policy.confirmation_ip, self.clock())

        async with self.transaction() as repository:
            challenge = await self.verify_code(
                repository, challenge_id, code, invitation_id, role=role
            )

        if challenge is None:
            raise IdentityError("challenge_invalid")

        digest = await self.passwords.hash(password)

        return InvitedRegistrationProof(challenge_id, invitation_id, code, digest, role)
