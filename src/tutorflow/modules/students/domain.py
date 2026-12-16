"""Правила карточек, профилей, приглашений и ответственности."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4


class StudentError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)

        self.code = code


MAX_ADULT_CONNECTIONS = 2
NAME_MAX_LENGTH = 120
TEXT_MAX_LENGTH = 4000
WELCOME_MAX_LENGTH = 2000
MONEY_QUANTUM = Decimal("0.01")
MAX_AMOUNT = Decimal("9999999999.99")
CURRENCY = "RUB"


def optional_text(value: str | None, maximum: int = TEXT_MAX_LENGTH) -> str | None:
    if value is None:
        return None

    value = value.strip()

    if len(value) > maximum or any(
        not character.isprintable() and character not in "\n\t" for character in value
    ):
        raise StudentError("invalid_student_data")

    return value or None


def card_name(value: str) -> str:
    normalized = optional_text(value, NAME_MAX_LENGTH)

    if normalized is None or not normalized.isprintable():
        raise StudentError("invalid_student_data")

    return normalized


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str = CURRENCY

    def __post_init__(self) -> None:
        if (
            self.currency != CURRENCY
            or not self.amount.is_finite()
            or not 0 <= self.amount <= MAX_AMOUNT
        ):
            raise StudentError("invalid_student_price")

        normalized = self.amount.quantize(MONEY_QUANTUM)

        if normalized != self.amount:
            raise StudentError("invalid_student_price")

        object.__setattr__(self, "amount", normalized)


@dataclass(frozen=True)
class StudentCard:
    id: UUID
    teacher_id: UUID
    name: str
    notes: str | None
    archived: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", card_name(self.name))
        object.__setattr__(self, "notes", optional_text(self.notes))

    @classmethod
    def create(cls, teacher_id: UUID, name: str, notes: str | None) -> StudentCard:
        return cls(uuid4(), teacher_id, name, notes)

    def change(self, fields: dict[str, str | None]) -> StudentCard:
        if not fields or fields.keys() - {"name", "notes"}:
            raise StudentError("invalid_student_data")

        return replace(self, **fields)

    def require_active(self) -> None:
        if self.archived:
            raise StudentError("student_card_archived")


@dataclass(frozen=True)
class LearningProfile:
    id: UUID
    card_id: UUID
    price: Money
    subject: str | None = None
    level: str | None = None
    goal: str | None = None
    duration: str | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        for name in ("subject", "level", "goal", "duration", "description"):
            object.__setattr__(self, name, optional_text(getattr(self, name)))


@dataclass(frozen=True)
class Invitation:
    id: UUID
    card_id: UUID
    token_digest: str
    created_at: datetime
    expires_at: datetime
    welcome: str | None
    consumed_at: datetime | None

    def __post_init__(self) -> None:
        if self.expires_at <= self.created_at:
            raise StudentError("invitation_invalid")

        object.__setattr__(self, "welcome", optional_text(self.welcome, WELCOME_MAX_LENGTH))

    def require_for(self, card: StudentCard, now: datetime) -> None:
        if self.card_id != card.id or card.archived:
            raise StudentError("invitation_invalid")

        self.require_active(now)

    def require_active(self, now: datetime) -> None:
        if self.consumed_at is not None or self.expires_at <= now:
            raise StudentError("invitation_invalid")


@dataclass(frozen=True)
class Connection:
    card_id: UUID
    teacher_id: UUID
    account_id: UUID


@dataclass(frozen=True)
class TeacherConnection:
    card_id: UUID
    teacher_id: UUID
    teacher_name: str | None
    archived: bool
    can_manage_schedule: bool


@dataclass(frozen=True)
class StudentPolicy:
    invitation_lifetime: timedelta = timedelta(days=7)
    invitation_access_attempts: int = 120
    invitation_issue_attempts: int = 30
    invitation_access_period: timedelta = timedelta(minutes=1)
    invitation_issue_period: timedelta = timedelta(hours=1)

    def __post_init__(self) -> None:
        if (
            self.invitation_lifetime <= timedelta(0)
            or self.invitation_access_period <= timedelta(0)
            or self.invitation_issue_period <= timedelta(0)
        ):
            raise ValueError("Периоды должны быть положительными")

        if min(self.invitation_access_attempts, self.invitation_issue_attempts) < 1:
            raise ValueError("Количество попыток должно быть положительным")


@dataclass(frozen=True)
class AdultAccessPolicy:
    max_connections: int = MAX_ADULT_CONNECTIONS

    def __post_init__(self) -> None:
        if not 1 <= self.max_connections <= MAX_ADULT_CONNECTIONS:
            raise ValueError("Лимит взрослых должен быть от одного до двух")

    def require_connection_space(self, connections: int) -> None:
        if connections >= self.max_connections:
            raise StudentError("adult_limit_reached")

    def require_invitation_space(self, connections: int, invitations: int) -> None:
        self.require_connection_space(connections + invitations)


SCHEDULING_RESPONSIBILITY = "scheduling"


@dataclass(frozen=True)
class Responsibility:
    card_id: UUID
    account_id: UUID
    assigned_at: datetime
    category: str = SCHEDULING_RESPONSIBILITY

    @classmethod
    def initial(
        cls, card_id: UUID, account_id: UUID, assigned_at: datetime, participant_count: int
    ) -> Responsibility | None:
        if participant_count != 1:
            return None

        return cls(card_id, account_id, assigned_at)
