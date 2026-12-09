"""Проверка контактов, криптографические токены и ограниченное хеширование паролей."""

import hashlib
import hmac
import re
import secrets
from asyncio import Semaphore, Task, create_task, shield, to_thread, wait_for
from collections.abc import Callable
from functools import partial
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from email_validator import EmailNotValidError, validate_email
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from tutorflow.modules.identity.domain import (
    CONTACT_MAX_LENGTH,
    REGISTRATION_CODE_DIGITS,
    Contact,
    ContactInput,
    ContactKind,
    IdentityError,
)


MINIMUM_MEMORY_KIB = 19 * 1024
MINIMUM_TIME_COST = 2


class PasswordHashingSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="IDENTITY_ARGON_", frozen=True, hide_input_in_errors=True
    )
    memory_kib: Annotated[int, Field(ge=MINIMUM_MEMORY_KIB)] = MINIMUM_MEMORY_KIB
    time_cost: Annotated[int, Field(ge=MINIMUM_TIME_COST)] = MINIMUM_TIME_COST
    parallelism: Annotated[int, Field(ge=1)] = 1
    max_concurrent: Annotated[int, Field(ge=1)] = 2
    wait_timeout_seconds: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 1


class ArgonPasswords:
    def __init__(self, settings: PasswordHashingSettings | None = None) -> None:
        self.settings = settings or PasswordHashingSettings()
        self.hasher = PasswordHasher(
            time_cost=self.settings.time_cost,
            memory_cost=self.settings.memory_kib,
            parallelism=self.settings.parallelism,
        )
        self._slots = Semaphore(self.settings.max_concurrent)
        self._jobs: set[Task[object]] = set()

    def needs_rehash(self, digest: str) -> bool:
        return self.hasher.check_needs_rehash(digest)

    async def hash(self, password: str) -> str:
        return await self._run(partial(self.hasher.hash, password))

    async def verify(self, digest: str, password: str) -> bool:
        try:
            return await self._run(partial(self.hasher.verify, digest, password))
        except (InvalidHashError, VerificationError):
            return False

    async def _run[T](self, operation: Callable[[], T]) -> T:
        try:
            await wait_for(self._slots.acquire(), timeout=self.settings.wait_timeout_seconds)
        except TimeoutError:
            raise IdentityError("identity_busy") from None

        job = create_task(to_thread(operation))

        self._jobs.add(job)
        job.add_done_callback(self._finished)

        return await shield(job)

    def _finished(self, job: Task[object]) -> None:
        self._jobs.discard(job)
        self._slots.release()

        if not job.cancelled():
            job.exception()


SESSION_TOKEN_BYTES = 32
MINIMUM_SECRET_BYTES = 32


class IdentitySecurity:
    def __init__(self, secret: bytes) -> None:
        if len(secret) < MINIMUM_SECRET_BYTES:
            raise ValueError("Недостаточная длина секрета Identity")

        self.secret = secret

    def digest(self, purpose: str, *parts: str) -> str:
        return hmac.digest(self.secret, "\0".join((purpose, *parts)).encode(), "sha256").hex()

    def registration_code(self, challenge_id: UUID) -> str:
        digest = int(self.digest("registration-delivery", str(challenge_id)), 16)

        return f"{digest % (10**REGISTRATION_CODE_DIGITS):0{REGISTRATION_CODE_DIGITS}d}"

    def registration_digest(self, challenge_id: UUID, code: str) -> str:
        return self.digest("registration", str(challenge_id), code)

    def new_session_token(self) -> str:
        return secrets.token_urlsafe(SESSION_TOKEN_BYTES)

    def session_digest(self, token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def csrf_token(self, token: str) -> str:
        return self.digest("csrf", token)

    def matches_csrf(self, token: str, supplied: str) -> bool:
        return hmac.compare_digest(self.csrf_token(token).encode(), supplied.encode())


PHONE_PATTERN = re.compile(r"\+[1-9][0-9]{7,14}")


class ValidatedContacts:
    def normalize(self, contact: ContactInput) -> Contact:
        if len(contact.value) > CONTACT_MAX_LENGTH:
            raise IdentityError("invalid_contact")

        value = contact.value.strip()

        if not value:
            raise IdentityError("invalid_contact")

        if contact.kind is ContactKind.PHONE:
            if not PHONE_PATTERN.fullmatch(value):
                raise IdentityError("invalid_contact")

            return Contact(contact.kind, value)

        if contact.kind is not ContactKind.EMAIL:
            raise IdentityError("invalid_contact")

        try:
            result = validate_email(value, check_deliverability=False, allow_smtputf8=False)
        except EmailNotValidError:
            raise IdentityError("invalid_contact") from None

        if result.ascii_email is None or len(result.ascii_email) > CONTACT_MAX_LENGTH:
            raise IdentityError("invalid_contact")

        return Contact(contact.kind, result.ascii_email.lower())
