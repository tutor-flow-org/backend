"""Публичные данные и порты Identity для соседних модулей."""

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from .domain import (
    CONTACT_MAX_LENGTH,
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    REGISTRATION_CODE_DIGITS,
    Role,
    require_invited_role,
)


@dataclass(frozen=True)
class Principal:
    account_id: UUID
    timezone: str | None


@dataclass(frozen=True)
class Actor:
    account_id: UUID
    role: Role
    timezone: str | None


@dataclass(frozen=True)
class PublicProfile:
    account_id: UUID
    display_name: str | None
    timezone: str | None


@dataclass(frozen=True)
class InvitedRegistrationProof:
    challenge_id: UUID
    invitation_id: UUID
    code: str = field(repr=False)
    password_hash: str = field(repr=False)
    role: Role

    def __post_init__(self) -> None:
        require_invited_role(self.role)


@dataclass(frozen=True)
class InvitedSession:
    account_id: UUID
    session_token: str = field(repr=False)
    csrf_token: str = field(repr=False)


@dataclass(frozen=True)
class ChildCredentials:
    account_id: UUID
    login: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class ChildManagement:
    account_id: UUID
    manager_id: UUID | None
    pending_manager_id: UUID | None


class InvitedAccounts(Protocol):
    async def create_child(self, manager_id: UUID) -> ChildCredentials: ...

    async def get_child_management(self, child_id: UUID) -> ChildManagement | None: ...

    async def list_managed_children(self, manager_id: UUID) -> list[ChildManagement]: ...

    async def request_child_transfer(
        self, child_id: UUID, manager_id: UUID, target_id: UUID
    ) -> None: ...

    async def accept_child_transfer(self, child_id: UUID, target_id: UUID) -> ChildCredentials: ...

    async def cancel_child_transfer(self, child_id: UUID, manager_id: UUID) -> None: ...

    async def release_child(self, child_id: UUID, manager_id: UUID) -> None: ...

    async def reset_child_password(self, child_id: UUID, manager_id: UUID) -> ChildCredentials: ...

    async def lock_profile(self, account_id: UUID, role: Role) -> PublicProfile | None: ...

    async def activate_role(self, account_id: UUID, role: Role) -> PublicProfile | None: ...

    async def profile(self, account_id: UUID) -> PublicProfile | None: ...

    async def profiles(self, account_ids: list[UUID]) -> dict[UUID, PublicProfile]: ...

    async def register(
        self, proof: InvitedRegistrationProof, previous_token: str | None
    ) -> InvitedSession: ...


class InvitedRegistration(Protocol):
    async def start_invited(
        self, kind: str, contact: str, invitation_id: UUID, ip: str, *, role: Role
    ) -> UUID: ...

    async def prepare_invited(
        self,
        challenge_id: UUID,
        code: str,
        password: str,
        invitation_id: UUID,
        ip: str,
        *,
        role: Role,
    ) -> InvitedRegistrationProof: ...

    async def deliver_pending(self, challenge_id: UUID | None = None) -> bool: ...


__all__ = [
    "Actor",
    "CONTACT_MAX_LENGTH",
    "ChildCredentials",
    "ChildManagement",
    "InvitedAccounts",
    "InvitedRegistration",
    "InvitedRegistrationProof",
    "InvitedSession",
    "PASSWORD_MAX_LENGTH",
    "PASSWORD_MIN_LENGTH",
    "Principal",
    "PublicProfile",
    "REGISTRATION_CODE_DIGITS",
    "Role",
]
