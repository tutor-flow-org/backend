"""Правила аккаунта, контактов, сессий и подтверждения."""

import hmac
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class IdentityError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code


CONTACT_MAX_LENGTH = 254
DISPLAY_NAME_MAX_LENGTH = 120
TIMEZONE_MAX_LENGTH = 80


class ContactKind(StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    CHILD = "child"


class Role(StrEnum):
    TEACHER = "teacher"
    STUDENT = "student"
    ADULT = "adult"


INVITED_ROLES = frozenset({Role.STUDENT, Role.ADULT})


@dataclass(frozen=True)
class Contact:
    kind: ContactKind
    value: str


@dataclass(frozen=True)
class Profile:
    display_name: str | None = None
    timezone: str | None = None


@dataclass(frozen=True)
class ProfileChange:
    fields: Mapping[str, str | None]

    def __post_init__(self) -> None:
        values = dict(self.fields)

        if not values or values.keys() - {"display_name", "timezone"}:
            raise ValueError("Укажите хотя бы одно поле")

        if (name := values.get("display_name")) is not None:
            name = name.strip()

            if (
                not name
                or len(name) > DISPLAY_NAME_MAX_LENGTH
                or any(not char.isprintable() for char in name)
            ):
                raise ValueError("Некорректное отображаемое имя")

            values["display_name"] = name

        if (timezone := values.get("timezone")) is not None:
            if timezone != "UTC" and (
                "/" not in timezone or timezone.startswith(("posix/", "right/"))
            ):
                raise ValueError("Неизвестный часовой пояс")

            try:
                ZoneInfo(timezone)
            except ZoneInfoNotFoundError, ValueError:
                raise ValueError("Неизвестный часовой пояс") from None

        object.__setattr__(self, "fields", MappingProxyType(values))


REGISTRATION_CODE_DIGITS = 8
PASSWORD_MIN_LENGTH = 15
PASSWORD_MAX_LENGTH = 128


@dataclass(frozen=True)
class AttemptLimit:
    attempts: int
    period: timedelta

    def __post_init__(self) -> None:
        if self.attempts < 1 or self.period <= timedelta(0):
            raise ValueError("Лимит попыток и период должны быть положительными")


@dataclass(frozen=True)
class IdentityPolicy:
    session_lifetime: timedelta = timedelta(days=7)
    code_lifetime: timedelta = timedelta(minutes=10)
    code_cooldown: timedelta = timedelta(seconds=45)
    code_attempts: int = 5
    delivery_attempts: int = 3
    delivery_retry_delay: timedelta = timedelta(minutes=1)
    registration_ip: AttemptLimit = AttemptLimit(30, timedelta(hours=1))
    registration_contact: AttemptLimit = AttemptLimit(5, timedelta(hours=1))
    confirmation_ip: AttemptLimit = AttemptLimit(60, timedelta(minutes=10))
    login_ip: AttemptLimit = AttemptLimit(60, timedelta(minutes=10))
    login_contact: AttemptLimit = AttemptLimit(10, timedelta(minutes=10))

    def __post_init__(self) -> None:
        if self.code_attempts < 1 or self.delivery_attempts < 1:
            raise ValueError("Количество попыток должно быть положительным")

        if any(
            value <= timedelta(0)
            for value in (
                self.session_lifetime,
                self.code_lifetime,
                self.code_cooldown,
                self.delivery_retry_delay,
            )
        ):
            raise ValueError("Сроки действия и интервалы должны быть положительными")


def validate_password(password: str, *, registering: bool) -> None:
    minimum = PASSWORD_MIN_LENGTH if registering else 1

    if not minimum <= len(password) <= PASSWORD_MAX_LENGTH:
        raise IdentityError("invalid_password")


def validate_registration_code(code: str) -> None:
    if len(code) != REGISTRATION_CODE_DIGITS or not code.isascii() or not code.isdigit():
        raise IdentityError("challenge_invalid")


def require_invited_role(role: Role) -> None:
    if role not in INVITED_ROLES:
        raise IdentityError("invalid_registration_role")


def valid_account_roles(roles: frozenset[object]) -> bool:
    return bool(roles) and all(isinstance(role, Role) for role in roles)


@dataclass(frozen=True)
class Account:
    id: UUID
    contact: Contact
    roles: frozenset[Role]
    password_hash: str = field(repr=False)
    verified_at: datetime
    profile: Profile = Profile()
    manager_id: UUID | None = None
    pending_manager_id: UUID | None = None

    def __post_init__(self) -> None:
        if not valid_account_roles(self.roles):
            raise ValueError("У аккаунта должен быть непустой набор ролей")

        object.__setattr__(self, "roles", frozenset(self.roles))

        if self.manager_id is not None and (
            self.contact.kind is not ContactKind.CHILD or self.roles != frozenset({Role.STUDENT})
        ):
            raise ValueError("Управляемый аккаунт должен быть детским аккаунтом ученика")

    def require_role_activation(self, role: Role) -> None:
        if self.manager_id is not None and role is not Role.STUDENT:
            raise IdentityError("child_account_managed")

    def require_child(self) -> None:
        if self.contact.kind is not ContactKind.CHILD:
            raise IdentityError("child_not_found")

    def require_child_manager(self, manager_id: UUID) -> None:
        self.require_child()

        if self.manager_id != manager_id:
            raise IdentityError("child_not_managed_by_actor")

    def require_independent_child(self) -> None:
        self.require_child()

        if self.manager_id is not None:
            raise IdentityError("child_account_managed")

    def require_role(self, role: Role) -> None:
        if role not in self.roles:
            raise IdentityError("role_not_enabled")


@dataclass(frozen=True)
class Registration:
    id: UUID
    contact: Contact
    code_digest: str = field(repr=False)
    sent_at: datetime
    expires_at: datetime
    remaining_attempts: int
    role: Role = Role.TEACHER
    invitation_id: UUID | None = None
    password_reset: bool = False
    reset_account_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.contact.kind is ContactKind.CHILD:
            raise IdentityError("invalid_contact")

        if not (
            self.role is Role.TEACHER
            and self.invitation_id is None
            or self.role in INVITED_ROLES
            and self.invitation_id is not None
        ):
            raise ValueError("Некорректное назначение регистрации")

        if self.password_reset and self.role is not Role.TEACHER:
            raise ValueError("Для восстановления пароля приглашение не применяется")

        if not self.password_reset and self.reset_account_id is not None:
            raise ValueError("Аккаунт восстановления допустим только при сбросе пароля")

        if self.remaining_attempts < 0 or self.expires_at <= self.sent_at:
            raise ValueError("Некорректный срок или количество попыток подтверждения")

    def is_active(self, now: datetime) -> bool:
        return self.expires_at > now and self.remaining_attempts > 0

    def matches(self, digest: str) -> bool:
        return hmac.compare_digest(self.code_digest, digest)

    def reject_code(self) -> Registration:
        return replace(self, remaining_attempts=self.remaining_attempts - 1)


@dataclass(frozen=True)
class Session:
    token_digest: str
    account_id: UUID
    expires_at: datetime


@dataclass(frozen=True)
class SignedIn:
    account: Account
    session_token: str = field(repr=False)
    csrf_token: str = field(repr=False)


@dataclass(frozen=True)
class RegistrationDelivery:
    challenge_id: UUID
    contact: Contact
    attempt: int


@dataclass(frozen=True)
class PurgedIdentityRecords:
    registrations: int
    sessions: int
    rate_windows: int


@dataclass(frozen=True)
class ContactInput:
    kind: ContactKind
    value: str = field(repr=False)
