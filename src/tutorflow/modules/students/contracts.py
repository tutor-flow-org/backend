"""Данные и порты общей транзакции карточек."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from tutorflow.modules.groups import GroupMemberships
from tutorflow.modules.identity import ChildManagement, InvitedAccounts, PublicProfile, Role

from .domain import Connection, Invitation, LearningProfile, Money, Responsibility, StudentCard


INVITATION_TOKEN_LENGTH = 43
PAGE_MAX_SIZE = 100
DEFAULT_PAGE_SIZE = 50


@dataclass(frozen=True)
class CardDetails:
    card: StudentCard
    account_id: UUID | None


@dataclass(frozen=True)
class IssuedInvitation:
    id: UUID
    token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True)
class InvitationPreview:
    teacher_id: UUID
    teacher_name: str | None
    welcome: str | None
    expires_at: datetime


@dataclass(frozen=True)
class AdultInvitationPreview:
    teacher_id: UUID
    teacher_name: str | None
    student_name: str
    welcome: str | None
    expires_at: datetime


@dataclass(frozen=True)
class AdultStudent:
    card_id: UUID
    student_name: str
    teacher_id: UUID
    teacher_name: str | None
    archived: bool
    can_manage_schedule: bool


@dataclass(frozen=True)
class AdultLearningProfile:
    id: UUID
    subject: str | None
    price: Money


@dataclass(frozen=True)
class StudentCardSummary:
    id: UUID
    teacher_id: UUID
    name: str
    archived: bool


@dataclass(frozen=True)
class ResponsibilityAssignment:
    card_id: UUID
    account_id: UUID | None
    role: Role | None


@dataclass(frozen=True)
class ChildAccountStatus:
    can_create: bool
    management: ChildManagement | None
    transfer_targets: list[PublicProfile]


class StudentsRepository(Protocol):
    async def count_participants(self, card_id: UUID) -> int: ...

    async def find_participant_role(self, card_id: UUID, account_id: UUID) -> Role | None: ...

    async def scheduling_responsibilities(
        self, account_id: UUID, card_ids: list[UUID]
    ) -> set[UUID]: ...

    async def find_responsibility(self, card_id: UUID) -> Responsibility | None: ...

    async def add_initial_responsibility(self, assignment: Responsibility) -> None: ...

    async def set_responsibility(self, assignment: Responsibility) -> None: ...

    async def add_card(self, card: StudentCard) -> None: ...

    async def find_card(
        self, card_id: UUID, teacher_id: UUID | None = None, *, lock: bool = False
    ) -> StudentCard | None: ...

    async def find_student_card(self, card_id: UUID, account_id: UUID) -> StudentCard | None: ...

    async def save_card(self, card: StudentCard) -> None: ...

    async def delete_card(self, card_id: UUID) -> None: ...

    async def list_cards(
        self, teacher_id: UUID, include_archived: bool, after_id: UUID | None, limit: int
    ) -> list[CardDetails]: ...

    async def save_profile(self, profile: LearningProfile) -> None: ...

    async def find_profile(self, card_id: UUID, profile_id: UUID) -> LearningProfile | None: ...

    async def list_profiles(
        self, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[LearningProfile]: ...

    async def delete_profile(self, card_id: UUID, profile_id: UUID) -> bool: ...

    async def save_invitation(self, invitation: Invitation) -> None: ...

    async def find_invitation(self, digest: str) -> Invitation | None: ...

    async def revoke_invitation(self, card_id: UUID) -> None: ...

    async def consume_invitation(self, invitation_id: UUID, now: datetime) -> bool: ...

    async def find_connection(self, card_id: UUID) -> Connection | None: ...

    async def find_teacher_connection(
        self, teacher_id: UUID, account_id: UUID
    ) -> Connection | None: ...

    async def add_connection(self, connection: Connection) -> None: ...

    async def delete_connection(self, card_id: UUID) -> None: ...

    async def list_connections(
        self, account_id: UUID, after_id: UUID | None, limit: int
    ) -> list[tuple[Connection, bool]]: ...


class AdultAccessRepository(Protocol):
    async def count_connections(self, card_id: UUID) -> int: ...

    async def add_connection(self, connection: Connection) -> None: ...

    async def find_connection(self, card_id: UUID, account_id: UUID) -> Connection | None: ...

    async def list_connections(self, card_id: UUID) -> list[Connection]: ...

    async def find_card_for_update(self, card_id: UUID, account_id: UUID) -> StudentCard | None: ...

    async def delete_connection(self, card_id: UUID, account_id: UUID) -> bool: ...

    async def list_student_cards(
        self, account_id: UUID, after_id: UUID | None, limit: int
    ) -> list[StudentCardSummary]: ...

    async def list_learning_profiles(
        self, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[AdultLearningProfile]: ...

    async def purge_expired_invitations(self, card_id: UUID) -> None: ...

    async def list_invitations(self, card_id: UUID) -> list[Invitation]: ...

    async def save_invitation(self, invitation: Invitation) -> None: ...

    async def find_invitation(self, digest: str) -> Invitation | None: ...

    async def find_card_invitation(
        self, card_id: UUID, invitation_id: UUID
    ) -> Invitation | None: ...

    async def revoke_invitation(self, card_id: UUID, invitation_id: UUID) -> None: ...

    async def revoke_invitations(self, card_id: UUID) -> None: ...

    async def consume_invitation(self, invitation_id: UUID) -> bool: ...


@dataclass(frozen=True)
class StudentsTransaction:
    students: StudentsRepository
    accounts: InvitedAccounts
    adults: AdultAccessRepository
    groups: GroupMemberships


class StudentsUnitOfWork(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[StudentsTransaction]: ...


class InvitationTokens(Protocol):
    def new_token(self) -> str: ...

    def digest(self, token: str) -> str: ...


class StudentRequests(Protocol):
    async def access(self, ip: str) -> None: ...

    async def issue(self, teacher_id: UUID) -> None: ...


class InvitedAccess(Protocol):
    @property
    def requests(self) -> StudentRequests: ...

    async def get_active(
        self, unit: StudentsTransaction, token: str
    ) -> tuple[StudentCard, Invitation]: ...

    async def connect(
        self, unit: StudentsTransaction, card: StudentCard, invitation: Invitation, account_id: UUID
    ) -> Connection: ...


class InvitationLookup(Protocol):
    async def find_invitation(self, digest: str) -> Invitation | None: ...
