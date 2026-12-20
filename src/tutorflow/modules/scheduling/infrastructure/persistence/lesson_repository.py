"""Транзакционные PostgreSQL-операции занятий, снимков, ответов и истории."""

from datetime import date, datetime
from decimal import Decimal
from itertools import batched
from uuid import UUID

from sqlalchemy import (
    Date,
    Numeric,
    Select,
    delete,
    func,
    literal,
    select,
    text,
    tuple_,
    type_coerce,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tutorflow.modules.scheduling.application.lesson_contracts import (
    CalendarWarning,
    LessonCursor,
    LessonRevision,
    PaymentMonth,
    SavedLessonRequest,
    TeachingPreferences,
)
from tutorflow.modules.scheduling.domain.completion import (
    CHARGEABLE_OUTCOME,
    NON_CHARGEABLE_ATTENDANCE,
    Attendance,
    LessonOutcome,
)
from tutorflow.modules.scheduling.domain.exceptions import LessonError
from tutorflow.modules.scheduling.domain.lessons import (
    Lesson,
    LessonConditions,
    LessonParticipant,
    ReplyState,
)
from tutorflow.modules.scheduling.domain.values import (
    LessonPayment,
    LessonPrice,
    LessonReceivable,
    RevisionKind,
)
from tutorflow.modules.scheduling.infrastructure.calendar_lock import lock_calendar
from tutorflow.modules.scheduling.infrastructure.models import CalendarBlock
from tutorflow.modules.scheduling.infrastructure.persistence.change_requests import (
    PostgresChangeRequests,
)
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_models import (
    LessonParticipantRow,
    LessonPaymentRow,
    LessonRevisionRow,
    LessonRow,
    TeachingPreferencesRow,
)
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_snapshots import (
    lesson_from_snapshot,
    lesson_snapshot,
)
from tutorflow.modules.scheduling.infrastructure.persistence.series_models import (
    SeriesOccurrenceRow,
    SeriesResponseOverrideRow,
)


def payment_from_row(
    row: LessonPaymentRow, starts_at: datetime, title: str | None
) -> LessonPayment:
    return LessonPayment(
        row.id,
        row.lesson_id,
        row.card_id,
        row.participant_name,
        starts_at,
        LessonPrice(row.received),
        row.received_on,
        row.revision,
        row.legacy,
        row.deleted,
        title,
    )


def lesson_values(lesson: Lesson) -> dict[str, object]:
    conditions = lesson.conditions

    return dict(
        starts_at=conditions.starts_at,
        timezone=conditions.timezone,
        duration_minutes=conditions.duration_minutes,
        title=conditions.title,
        subject=conditions.subject,
        delivery_format=conditions.delivery_format,
        private_notes=conditions.private_notes,
        id=lesson.id,
        teacher_id=lesson.teacher_id,
        group_id=lesson.group_id,
        group_name=lesson.group_name,
        confirmation=lesson.confirmation,
        version=lesson.version,
        deleted=lesson.deleted,
        cancelled=lesson.cancelled,
        cancellation_reason=lesson.cancellation_reason,
        outcome=lesson.outcome,
        completion_notes=lesson.completion_notes,
        meeting_url=lesson.meeting_url,
    )


def participant_values(lesson: Lesson) -> list[dict[str, object]]:
    return [
        dict(
            lesson_id=lesson.id,
            card_id=item.card_id,
            name=item.name,
            amount=item.price.amount,
            profile_id=item.profile_id,
            profile_subject=item.profile_subject,
            state=item.state,
            deadline=item.deadline,
            response_by=item.response_by,
            replied_at=item.replied_at,
            cancelled=item.cancelled,
            cancellation_reason=item.cancellation_reason,
            attendance=item.attendance,
        )
        for item in lesson.participants
    ]


def participant_value(row: LessonParticipantRow) -> LessonParticipant:
    return LessonParticipant(
        row.card_id,
        row.name,
        LessonPrice(row.amount),
        row.profile_id,
        row.profile_subject,
        ReplyState(row.state),
        row.deadline,
        row.response_by,
        row.replied_at,
        row.cancelled,
        row.cancellation_reason,
        Attendance(row.attendance),
    )


class PostgresLessonsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def lock_calendar(self, teacher_id: UUID) -> None:
        await lock_calendar(self.db, teacher_id)

    async def hydrate(self, rows: list[LessonRow]) -> list[Lesson]:
        if not rows:
            return []

        links = (
            await self.db.scalars(
                select(SeriesOccurrenceRow).where(
                    SeriesOccurrenceRow.lesson_id.in_([row.id for row in rows])
                )
            )
        ).all()
        series_by_lesson = {link.lesson_id: link for link in links}

        participants = await self.db.scalars(
            select(LessonParticipantRow)
            .where(LessonParticipantRow.lesson_id.in_([row.id for row in rows]))
            .order_by(LessonParticipantRow.card_id)
            .execution_options(populate_existing=True)
        )
        by_lesson: dict[UUID, list[LessonParticipant]] = {}

        for row in participants:
            by_lesson.setdefault(row.lesson_id, []).append(participant_value(row))

        return [
            Lesson(
                row.id,
                row.teacher_id,
                LessonConditions(
                    row.starts_at,
                    row.timezone,
                    row.duration_minutes,
                    row.title,
                    row.subject,
                    row.delivery_format,
                    row.private_notes,
                ),
                tuple(by_lesson.get(row.id, [])),
                row.group_id,
                row.group_name,
                row.confirmation,
                row.version,
                row.deleted,
                series_by_lesson[row.id].series_id if row.id in series_by_lesson else None,
                series_by_lesson[row.id].local_date if row.id in series_by_lesson else None,
                row.cancelled,
                row.cancellation_reason,
                LessonOutcome(row.outcome),
                row.completion_notes,
                row.meeting_url,
            )
            for row in rows
        ]

    async def find(
        self,
        lesson_id: UUID,
        teacher_id: UUID | None = None,
        *,
        lock: bool = False,
        include_deleted: bool = False,
    ) -> Lesson | None:
        query = (
            select(LessonRow)
            .where(LessonRow.id == lesson_id)
            .execution_options(populate_existing=True)
        )

        if teacher_id is not None:
            query = query.where(LessonRow.teacher_id == teacher_id)

        if not include_deleted:
            query = query.where(LessonRow.deleted.is_(False))

        if lock:
            query = query.with_for_update()

        row = await self.db.scalar(query)

        return (await self.hydrate([row]))[0] if row is not None else None

    @staticmethod
    def _payment_query() -> Select[LessonPaymentRow, datetime, str | None, str | None]:
        return select(
            LessonPaymentRow,
            LessonRow.starts_at,
            LessonRow.title,
            LessonRow.subject,
        ).join(LessonRow, LessonPaymentRow.lesson_id == LessonRow.id)

    async def list_payments(
        self,
        teacher_id: UUID,
        start: datetime | None,
        end: datetime | None,
        after_id: UUID | None,
        limit: int,
        lesson_id: UUID | None = None,
    ) -> list[LessonPayment]:
        query = self._payment_query().where(
            LessonRow.teacher_id == teacher_id, ~LessonPaymentRow.deleted
        )

        if start is not None and end is not None:
            query = query.where(LessonRow.starts_at >= start, LessonRow.starts_at < end)

        if after_id is not None:
            query = query.where(LessonPaymentRow.id > after_id)

        if lesson_id is not None:
            query = query.where(LessonPaymentRow.lesson_id == lesson_id)

        rows = await self.db.execute(query.order_by(LessonPaymentRow.id).limit(limit))

        return [
            payment_from_row(row, starts_at, title or subject)
            for row, starts_at, title, subject in rows
        ]

    async def payment_months(self, teacher_id: UUID) -> list[PaymentMonth]:
        local_day = func.timezone(LessonRow.timezone, LessonRow.starts_at).cast(Date)
        receipt_month = func.to_char(
            func.coalesce(LessonPaymentRow.received_on, local_day), "YYYY-MM"
        )
        lesson_month = func.to_char(local_day, "YYYY-MM")
        # Два независимых агрегата: несколько оплат за один урок не умножают число занятий.
        receipts = (
            select(
                receipt_month.label("period"),
                func.sum(LessonPaymentRow.received).label("amount"),
                func.count().label("payments"),
                literal(0).label("lessons"),
            )
            .select_from(LessonPaymentRow)
            .join(LessonRow, LessonRow.id == LessonPaymentRow.lesson_id)
            .where(LessonRow.teacher_id == teacher_id, ~LessonPaymentRow.deleted)
            .group_by(receipt_month)
        )
        held = (
            select(
                lesson_month.label("period"),
                literal(Decimal("0.00")).label("amount"),
                literal(0).label("payments"),
                func.count().label("lessons"),
            )
            .select_from(LessonRow)
            .where(
                LessonRow.teacher_id == teacher_id,
                ~LessonRow.deleted,
                ~LessonRow.cancelled,
                LessonRow.outcome == CHARGEABLE_OUTCOME,
            )
            .group_by(lesson_month)
        )
        data = union_all(receipts, held).subquery()
        rows = await self.db.execute(
            select(
                data.c.period,
                func.sum(data.c.amount),
                func.sum(data.c.payments),
                func.sum(data.c.lessons),
            )
            .group_by(data.c.period)
            .order_by(data.c.period)
        )

        return [
            PaymentMonth(month, amount, int(payments), int(lessons))
            for month, amount, payments, lessons in rows
        ]

    async def list_payment_history(
        self, teacher_id: UUID, start: date, end: date, after_id: UUID | None, limit: int
    ) -> list[LessonPayment]:
        # У старых записей хранится только урок, дату поступления определить нельзя.
        history_day = func.coalesce(
            LessonPaymentRow.received_on,
            func.timezone(LessonRow.timezone, LessonRow.starts_at).cast(Date),
        )
        query = self._payment_query().where(
            LessonRow.teacher_id == teacher_id,
            ~LessonPaymentRow.deleted,
            history_day >= start,
            history_day < end,
        )

        if after_id is not None:
            query = query.where(LessonPaymentRow.id > after_id)

        rows = await self.db.execute(query.order_by(LessonPaymentRow.id).limit(limit))

        return [
            payment_from_row(row, starts_at, title or subject)
            for row, starts_at, title, subject in rows
        ]

    async def find_payment(self, lesson_id: UUID, card_id: UUID) -> LessonPayment | None:
        result = (
            await self.db.execute(
                self._payment_query().where(
                    LessonPaymentRow.lesson_id == lesson_id,
                    LessonPaymentRow.card_id == card_id,
                    LessonPaymentRow.legacy,
                )
            )
        ).one_or_none()

        if result is None:
            return None

        row, starts_at, title, subject = result

        return payment_from_row(row, starts_at, title or subject)

    async def find_payment_entry(
        self, lesson_id: UUID, card_id: UUID, payment_id: UUID
    ) -> LessonPayment | None:
        result = (
            await self.db.execute(
                self._payment_query().where(
                    LessonPaymentRow.lesson_id == lesson_id,
                    LessonPaymentRow.card_id == card_id,
                    LessonPaymentRow.id == payment_id,
                )
            )
        ).one_or_none()

        if result is None:
            return None

        row, starts_at, title, subject = result

        return payment_from_row(row, starts_at, title or subject)

    async def save_payment(self, payment: LessonPayment) -> None:
        statement = insert(LessonPaymentRow).values(
            id=payment.id,
            lesson_id=payment.lesson_id,
            card_id=payment.card_id,
            participant_name=payment.participant_name,
            received=payment.received.amount,
            revision=payment.revision,
        )

        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[LessonPaymentRow.lesson_id, LessonPaymentRow.card_id],
                index_where=text("legacy"),
                set_={
                    "received": payment.received.amount,
                    "revision": payment.revision,
                    "deleted": False,
                },
            )
        )

    async def add_payment_entry(self, payment: LessonPayment) -> bool:
        statement = (
            insert(LessonPaymentRow)
            .values(
                id=payment.id,
                lesson_id=payment.lesson_id,
                card_id=payment.card_id,
                participant_name=payment.participant_name,
                received=payment.received.amount,
                received_on=payment.received_on,
                legacy=False,
            )
            .on_conflict_do_nothing(index_elements=[LessonPaymentRow.id])
            .returning(LessonPaymentRow.id)
        )

        return await self.db.scalar(statement) is not None

    async def save_payment_entry(self, payment: LessonPayment) -> None:
        await self.db.execute(
            update(LessonPaymentRow)
            .where(LessonPaymentRow.id == payment.id)
            .values(
                received=payment.received.amount,
                received_on=payment.received_on,
                revision=payment.revision,
                deleted=payment.deleted,
            )
        )

    async def remove_payment(self, lesson_id: UUID, card_id: UUID) -> None:
        await self.db.execute(
            delete(LessonPaymentRow).where(
                LessonPaymentRow.lesson_id == lesson_id,
                LessonPaymentRow.card_id == card_id,
                LessonPaymentRow.legacy,
            )
        )

    @staticmethod
    def _receivable_query(
        teacher_id: UUID, lesson_id: UUID | None
    ) -> Select[UUID, UUID, str, str | None, str | None, datetime, Decimal, Decimal]:
        per_participant = (
            select(
                LessonPaymentRow.lesson_id,
                LessonPaymentRow.card_id,
                func.sum(LessonPaymentRow.received).label("paid"),
            )
            .join(LessonRow, LessonRow.id == LessonPaymentRow.lesson_id)
            .where(LessonRow.teacher_id == teacher_id, ~LessonPaymentRow.deleted)
            .group_by(LessonPaymentRow.lesson_id, LessonPaymentRow.card_id)
        )

        if lesson_id is not None:
            per_participant = per_participant.where(LessonPaymentRow.lesson_id == lesson_id)

        totals = per_participant.subquery()
        received = type_coerce(func.coalesce(totals.c.paid, Decimal("0.00")), Numeric())
        query = (
            select(
                LessonRow.id,
                LessonParticipantRow.card_id,
                LessonParticipantRow.name,
                LessonRow.title,
                LessonRow.subject,
                LessonRow.starts_at,
                LessonParticipantRow.amount,
                received.label("received"),
            )
            .join(LessonParticipantRow, LessonParticipantRow.lesson_id == LessonRow.id)
            .outerjoin(
                totals,
                (totals.c.lesson_id == LessonRow.id)
                & (totals.c.card_id == LessonParticipantRow.card_id),
            )
            .where(
                LessonRow.teacher_id == teacher_id,
                ~LessonRow.deleted,
                ~LessonRow.cancelled,
                LessonRow.outcome == CHARGEABLE_OUTCOME,
                ~LessonParticipantRow.cancelled,
                LessonParticipantRow.attendance != NON_CHARGEABLE_ATTENDANCE,
                LessonParticipantRow.amount > 0,
            )
        )

        if lesson_id is not None:
            return query.where(LessonRow.id == lesson_id)

        return query.where(LessonParticipantRow.amount > received)

    async def list_receivables(
        self,
        teacher_id: UUID,
        after: tuple[datetime, UUID, UUID] | None,
        limit: int,
        lesson_id: UUID | None = None,
    ) -> list[LessonReceivable]:
        query = self._receivable_query(teacher_id, lesson_id)

        if after is not None:
            query = query.where(
                tuple_(LessonRow.starts_at, LessonRow.id, LessonParticipantRow.card_id) > after
            )

        rows = await self.db.execute(
            query.order_by(LessonRow.starts_at, LessonRow.id, LessonParticipantRow.card_id).limit(
                limit
            )
        )

        return [
            LessonReceivable(
                lesson, card, name, title or subject, starts_at, LessonPrice(charged), received
            )
            for lesson, card, name, title, subject, starts_at, charged, received in rows
        ]

    async def count_unpaid_lessons(self, teacher_id: UUID) -> int:
        unpaid = (
            self._receivable_query(teacher_id, None)
            .with_only_columns(LessonRow.id)
            .distinct()
            .subquery()
        )

        return (await self.db.scalar(select(func.count()).select_from(unpaid))) or 0

    async def find_request(self, teacher_id: UUID, request_id: UUID) -> SavedLessonRequest | None:
        row = await self.db.scalar(
            select(LessonRow).where(
                LessonRow.teacher_id == teacher_id, LessonRow.request_id == request_id
            )
        )

        return (
            SavedLessonRequest(row.fingerprint, (await self.hydrate([row]))[0])
            if row is not None
            else None
        )

    async def add(self, lesson: Lesson, request_id: UUID | None, fingerprint: str) -> bool:
        statement = (
            insert(LessonRow)
            .values(**lesson_values(lesson), request_id=request_id, fingerprint=fingerprint)
            .on_conflict_do_nothing()
            .returning(LessonRow.id)
        )

        if await self.db.scalar(statement) is None:
            return False

        await self.save_participants(lesson)

        return True

    async def add_prepared(self, items: list[tuple[Lesson, str]]) -> set[UUID]:
        # Rows are new; no participant deletion or upsert is needed after a successful insert.
        inserted: set[UUID] = set()
        unique: dict[UUID, tuple[Lesson, str]] = {}

        for lesson, fingerprint in items:
            unique.setdefault(lesson.id, (lesson, fingerprint))

        for batch in batched(unique.values(), 100, strict=False):
            statement = (
                insert(LessonRow)
                .values(
                    [
                        lesson_values(lesson) | dict(request_id=None, fingerprint=fingerprint)
                        for lesson, fingerprint in batch
                    ]
                )
                .on_conflict_do_nothing()
                .returning(LessonRow.id)
            )
            ids = set(await self.db.scalars(statement))
            participants = (
                values
                for lesson, _ in batch
                if lesson.id in ids
                for values in participant_values(lesson)
            )

            for rows in batched(participants, 250, strict=False):
                await self.db.execute(insert(LessonParticipantRow).values(list(rows)))

            inserted.update(ids)

        return inserted

    async def append_revisions(self, revisions: list[LessonRevision]) -> None:
        for batch in batched(revisions, 100, strict=False):
            await self.db.execute(
                insert(LessonRevisionRow).values(
                    [
                        dict(
                            id=revision.id,
                            lesson_id=revision.lesson.id,
                            actor_id=revision.actor_id,
                            happened_at=revision.happened_at,
                            kind=revision.kind,
                            snapshot=lesson_snapshot(revision.lesson),
                        )
                        for revision in batch
                    ]
                )
            )

    async def save(self, lesson: Lesson) -> None:
        await self.db.execute(
            update(LessonRow)
            .where(LessonRow.id == lesson.id, LessonRow.teacher_id == lesson.teacher_id)
            .values(**lesson_values(lesson))
        )
        await self.save_participants(lesson)
        await PostgresChangeRequests(self.db).supersede(lesson.id, lesson.version)

    async def save_participants(self, lesson: Lesson) -> None:
        condition = LessonParticipantRow.lesson_id == lesson.id
        card_ids = [participant.card_id for participant in lesson.participants]

        if card_ids:
            condition = condition & LessonParticipantRow.card_id.not_in(card_ids)

        await self.db.execute(delete(LessonParticipantRow).where(condition))

        if not lesson.participants:
            return

        values = participant_values(lesson)
        statement = insert(LessonParticipantRow).values(values)
        fields = (
            "name",
            "amount",
            "profile_id",
            "profile_subject",
            "state",
            "deadline",
            "response_by",
            "replied_at",
            "cancelled",
            "cancellation_reason",
            "attendance",
        )

        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[LessonParticipantRow.lesson_id, LessonParticipantRow.card_id],
                set_={name: getattr(statement.excluded, name) for name in fields},
            )
        )

    async def append_revision(self, revision: LessonRevision) -> None:
        self.db.add(
            LessonRevisionRow(
                id=revision.id,
                lesson_id=revision.lesson.id,
                actor_id=revision.actor_id,
                happened_at=revision.happened_at,
                kind=revision.kind,
                snapshot=lesson_snapshot(revision.lesson),
            )
        )
        await self.db.flush()

    async def history(
        self, lesson_id: UUID, after_id: UUID | None, limit: int
    ) -> list[LessonRevision]:
        query = select(LessonRevisionRow).where(LessonRevisionRow.lesson_id == lesson_id)

        if after_id is not None:
            sequence = await self.db.scalar(
                select(LessonRevisionRow.sequence).where(
                    LessonRevisionRow.id == after_id, LessonRevisionRow.lesson_id == lesson_id
                )
            )

            if sequence is None:
                raise LessonError("invalid_lesson_cursor")

            query = query.where(LessonRevisionRow.sequence > sequence)

        rows = await self.db.scalars(query.order_by(LessonRevisionRow.sequence).limit(limit))

        return [
            LessonRevision(
                row.id,
                row.actor_id,
                row.happened_at,
                RevisionKind(row.kind),
                lesson_from_snapshot(row.snapshot),
            )
            for row in rows
        ]

    async def for_teacher(
        self,
        teacher_id: UUID,
        start: datetime,
        end: datetime,
        cursor: LessonCursor | None,
        limit: int,
        group_id: UUID | None = None,
    ) -> list[Lesson]:
        query = select(LessonRow).where(
            LessonRow.teacher_id == teacher_id,
            LessonRow.deleted.is_(False),
            LessonRow.starts_at < end,
            LessonRow.starts_at + LessonRow.duration_minutes * text("interval '1 minute'") > start,
        )

        if group_id is not None:
            query = query.where(LessonRow.group_id == group_id)

        if cursor is not None:
            query = query.where(
                tuple_(LessonRow.starts_at, LessonRow.id) > (cursor.starts_at, cursor.id)
            )

        rows = (
            await self.db.scalars(query.order_by(LessonRow.starts_at, LessonRow.id).limit(limit))
        ).all()

        return await self.hydrate(list(rows))

    async def for_card(
        self,
        card_id: UUID,
        teacher_id: UUID,
        start: datetime,
        end: datetime,
        cursor: LessonCursor | None,
        limit: int,
        group_id: UUID | None = None,
    ) -> list[Lesson]:
        query = (
            select(LessonRow)
            .join(LessonParticipantRow, LessonParticipantRow.lesson_id == LessonRow.id)
            .where(
                LessonParticipantRow.card_id == card_id,
                LessonRow.teacher_id == teacher_id,
                LessonRow.deleted.is_(False),
                LessonRow.starts_at < end,
                LessonRow.starts_at + LessonRow.duration_minutes * text("interval '1 minute'")
                > start,
            )
        )

        if group_id is not None:
            query = query.where(LessonRow.group_id == group_id)

        if cursor is not None:
            query = query.where(
                tuple_(LessonRow.starts_at, LessonRow.id) > (cursor.starts_at, cursor.id)
            )

        rows = (
            await self.db.scalars(query.order_by(LessonRow.starts_at, LessonRow.id).limit(limit))
        ).all()

        return await self.hydrate(list(rows))

    async def unfinished(
        self,
        teacher_id: UUID,
        start: datetime,
        end: datetime,
        now: datetime,
        after_id: UUID | None,
        limit: int,
    ) -> list[Lesson]:
        query = select(LessonRow).where(
            LessonRow.teacher_id == teacher_id,
            LessonRow.deleted.is_(False),
            LessonRow.cancelled.is_(False),
            LessonRow.outcome == LessonOutcome.UNRECORDED,
            LessonRow.starts_at >= start,
            LessonRow.starts_at < end,
            LessonRow.starts_at + LessonRow.duration_minutes * text("interval '1 minute'") <= now,
        )

        if after_id is not None:
            query = query.where(LessonRow.id > after_id)

        rows = await self.db.scalars(query.order_by(LessonRow.id).limit(limit))

        return await self.hydrate(list(rows))

    async def warnings(self, lesson: Lesson, limit: int) -> list[CalendarWarning]:
        other_lessons = select(
            LessonRow.id.label("event_id"),
            literal("lesson_overlap").label("code"),
            LessonRow.starts_at.label("starts_at"),
        ).where(
            LessonRow.teacher_id == lesson.teacher_id,
            LessonRow.id != lesson.id,
            LessonRow.cancelled.is_(False),
            LessonRow.deleted.is_(False),
            LessonRow.starts_at < lesson.conditions.ends_at,
            LessonRow.starts_at + LessonRow.duration_minutes * text("interval '1 minute'")
            > lesson.conditions.starts_at,
        )
        blocks = select(
            CalendarBlock.id.label("event_id"),
            literal("calendar_block_overlap").label("code"),
            CalendarBlock.starts_at.label("starts_at"),
        ).where(
            CalendarBlock.owner_id == lesson.teacher_id,
            CalendarBlock.starts_at < lesson.conditions.ends_at,
            CalendarBlock.starts_at + CalendarBlock.duration_minutes * text("interval '1 minute'")
            > lesson.conditions.starts_at,
        )
        rows = await self.db.execute(
            union_all(other_lessons, blocks).order_by("starts_at", "event_id").limit(limit)
        )

        return [CalendarWarning(code, event_id) for event_id, code, _ in rows]

    async def preferences(self, teacher_id: UUID) -> TeachingPreferences:
        row = await self.db.get(TeachingPreferencesRow, teacher_id)

        return (
            TeachingPreferences(
                LessonPrice(row.amount) if row.amount is not None else None, row.duration_minutes
            )
            if row
            else TeachingPreferences()
        )

    async def save_preferences(self, teacher_id: UUID, preferences: TeachingPreferences) -> None:
        statement = insert(TeachingPreferencesRow).values(
            teacher_id=teacher_id,
            amount=preferences.price.amount if preferences.price else None,
            duration_minutes=preferences.duration_minutes,
        )

        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[TeachingPreferencesRow.teacher_id],
                set_={
                    "amount": statement.excluded.amount,
                    "duration_minutes": statement.excluded.duration_minutes,
                },
            )
        )

    async def mark_exception(self, lesson_id: UUID) -> None:
        await self.db.execute(
            update(SeriesOccurrenceRow)
            .where(SeriesOccurrenceRow.lesson_id == lesson_id)
            .values(customized=True)
        )

    async def mark_response_exception(self, lesson_id: UUID, card_id: UUID) -> None:
        if (
            await self.db.scalar(
                select(SeriesOccurrenceRow.lesson_id).where(
                    SeriesOccurrenceRow.lesson_id == lesson_id
                )
            )
            is not None
        ):
            await self.db.execute(
                insert(SeriesResponseOverrideRow)
                .values(lesson_id=lesson_id, card_id=card_id)
                .on_conflict_do_nothing()
            )
