"""Доступность начисления и повтор операции с поступлением."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from tutorflow.modules.scheduling.domain.completion import Attendance, LessonOutcome
from tutorflow.modules.scheduling.domain.exceptions import LessonError
from tutorflow.modules.scheduling.domain.lessons import Lesson, LessonConditions, LessonParticipant
from tutorflow.modules.scheduling.domain.values import LessonPayment, LessonPrice, LessonReceivable


NOW = datetime(2026, 12, 17, tzinfo=UTC)
PRICE = LessonPrice(Decimal("1200.00"))


def test_receivable_requires_held_lesson_and_bills_only_eligible_participants():
    participant = LessonParticipant(uuid4(), "Ученик", PRICE)
    absent = LessonParticipant(uuid4(), "Отсутствовал", PRICE, attendance=Attendance.ABSENT)
    cancelled = LessonParticipant(uuid4(), "Отмена", PRICE, cancelled=True)
    free = LessonParticipant(uuid4(), "Пробное", LessonPrice(Decimal("0")))
    lesson = Lesson(
        uuid4(),
        uuid4(),
        LessonConditions(NOW, "UTC", 60),
        (participant, absent, cancelled, free),
    )

    with pytest.raises(LessonError, match="lesson_not_chargeable"):
        lesson.charge_participant(participant.card_id)

    held = lesson.complete(LessonOutcome.HELD, {}, None, NOW, lesson.version)

    assert held.charge_participant(participant.card_id).price == PRICE

    for other in (absent, cancelled, free):
        with pytest.raises(LessonError, match="lesson_not_chargeable"):
            held.charge_participant(other.card_id)

    missed = held.complete(LessonOutcome.NOT_HELD, {}, None, NOW, held.version)

    with pytest.raises(LessonError, match="lesson_not_chargeable"):
        missed.charge_participant(participant.card_id)


def test_partial_balance_and_revision_checked_receipt_correction():
    day = date(2026, 12, 17)
    amount = LessonPrice(Decimal("500"))
    entry = LessonPayment(uuid4(), uuid4(), uuid4(), "Ученик", NOW, amount, day, legacy=False)
    balance = LessonReceivable(
        entry.lesson_id, entry.card_id, "Ученик", None, NOW, PRICE, amount.amount
    )

    assert balance.balance == Decimal("700.00")
    assert entry.record_amount(amount, day, None) is entry

    changed = entry.record_amount(LessonPrice(Decimal("550")), day, 1)

    assert changed.revision == 2

    with pytest.raises(LessonError, match="lesson_payment_date_required"):
        changed.record_amount(amount, None, 2)

    with pytest.raises(LessonError, match="lesson_payment_conflict"):
        changed.record_amount(amount, day, 1)

    deleted = changed.remove(2)

    assert deleted.remove(2) is deleted

    with pytest.raises(LessonError, match="lesson_payment_conflict"):
        deleted.record_amount(changed.received, day, None)


def test_legacy_payment_amount_correction_does_not_invent_date():
    legacy = LessonPayment(uuid4(), uuid4(), uuid4(), "Ученик", NOW, PRICE)
    corrected = legacy.record_amount(LessonPrice(Decimal("500")), None, 1)

    assert corrected.received_on is None
    assert corrected.received.amount == Decimal("500.00")
