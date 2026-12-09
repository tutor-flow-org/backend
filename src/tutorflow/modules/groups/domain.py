"""Правила группы, членства, стоимости и предметные проекции."""

from dataclasses import dataclass, replace
from decimal import Decimal
from uuid import UUID, uuid4


class GroupError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code

        super().__init__(code)


NAME_MAX_LENGTH = 120

NOTES_MAX_LENGTH = 4000

PRICE_QUANTUM = Decimal("0.01")

MAX_PRICE = Decimal("9999999999.99")

CURRENCY = "RUB"


def normalized_text(value: str | None, maximum: int) -> str | None:
    if value is None:
        return None

    value = value.strip()

    if len(value) > maximum or any(not ch.isprintable() and ch not in "\n\t" for ch in value):
        raise GroupError("invalid_group_data")

    return value or None


def group_name(value: str | None) -> str:
    value = normalized_text(value, NAME_MAX_LENGTH)

    if value is None or not value.isprintable():
        raise GroupError("invalid_group_data")

    return value


@dataclass(frozen=True)
class Price:
    amount: Decimal

    def __post_init__(self) -> None:
        if not self.amount.is_finite() or not 0 <= self.amount <= MAX_PRICE:
            raise GroupError("invalid_group_price")

        normalized = self.amount.quantize(PRICE_QUANTUM)

        if normalized != self.amount:
            raise GroupError("invalid_group_price")

        object.__setattr__(self, "amount", normalized)


@dataclass(frozen=True)
class Group:
    id: UUID
    teacher_id: UUID
    name: str
    notes: str | None
    archived: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", group_name(self.name))
        object.__setattr__(self, "notes", normalized_text(self.notes, NOTES_MAX_LENGTH))

    @classmethod
    def create(cls, teacher_id: UUID, name: str, notes: str | None) -> "Group":
        return cls(uuid4(), teacher_id, name, notes)

    def require_active(self) -> None:
        if self.archived:
            raise GroupError("group_archived")

    def change(self, fields: dict[str, str | None]) -> "Group":
        self.require_active()

        if not fields or fields.keys() - {"name", "notes"}:
            raise GroupError("invalid_group_data")

        return replace(self, **fields)

    def set_archived(self, archived: bool) -> "Group":
        return replace(self, archived=archived)


@dataclass(frozen=True)
class Member:
    group_id: UUID
    teacher_id: UUID
    card_id: UUID
    price: Price


@dataclass(frozen=True)
class GroupOverview:
    group: Group
    total: Decimal


@dataclass(frozen=True)
class MemberOverview:
    member: Member
    name: str


@dataclass(frozen=True)
class Participation:
    group_id: UUID
    teacher_id: UUID
    name: str
    archived: bool
    card_id: UUID
    amount: Decimal
