"""Кабинетная проекция из расписания, связей карточек и выданных работ."""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import DateTime, Uuid, and_, cast, func, literal, select, true
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tutorflow.modules.assignments.infrastructure.persistence.work_models import (
    WorkItemRow,
    WorkRow,
)
from tutorflow.modules.identity import Actor, Role
from tutorflow.modules.notifications.service import (
    FEED_LIMIT,
    HISTORY_WINDOW,
    Notification,
    NotificationKind,
    feed,
    lesson_change,
)
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_models import (
    LessonParticipantRow,
    LessonRevisionRow,
    LessonRow,
)
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_snapshots import LessonSnapshot
from tutorflow.modules.students.models import ConnectionModel, StudentCardModel


class PostgresNotificationFeed:
    def __init__(
        self, engine: AsyncEngine, clock: Callable[[], datetime], reminder_lead: timedelta
    ) -> None:
        self.sessions = async_sessionmaker(
            engine.execution_options(isolation_level="REPEATABLE READ")
        )
        self.clock = clock
        self.reminder_lead = reminder_lead

    async def list(self, actor: Actor) -> list[Notification]:
        now = self.clock()

        async with self.sessions.begin() as db:
            items = await self._lessons(db, actor, now)

            if actor.role is not Role.TEACHER:
                items.extend(await self._works(db, actor, now))

        return feed(items)

    async def _lessons(self, db: AsyncSession, actor: Actor, now: datetime) -> list[Notification]:
        visible = _lesson_recipients(actor)
        reminder_lessons = (
            select(visible)
            .where(
                visible.c.starts_at > now,
                visible.c.starts_at <= now + self.reminder_lead,
                ~visible.c.cancelled,
                ~visible.c.deleted,
                ~visible.c.participation_cancelled,
                visible.c.outcome == "unrecorded",
            )
            .distinct(visible.c.lesson_id)
            .order_by(visible.c.lesson_id, visible.c.card_id.desc())
            .subquery()
        )
        reminders = (
            select(reminder_lessons)
            .order_by(reminder_lessons.c.starts_at.desc(), reminder_lessons.c.lesson_id.desc())
            .limit(FEED_LIMIT)
        )
        items = [
            Notification(
                f"lesson-reminder:{row.lesson_id}",
                NotificationKind.LESSON_REMINDER,
                row.title or row.subject or "Занятие",
                row.starts_at - self.reminder_lead,
                row.card_id,
                row.lesson_id,
                row.starts_at,
            )
            for row in await db.execute(reminders)
        ]
        revision = LessonRevisionRow
        predecessor = LessonRevisionRow.__table__.alias("previous_revision")
        previous = (
            select(predecessor.c.snapshot)
            .where(
                predecessor.c.lesson_id == revision.lesson_id,
                predecessor.c.sequence < revision.sequence,
            )
            .order_by(predecessor.c.sequence.desc())
            .limit(1)
            .correlate(revision)
            .lateral()
        )
        revisions = (
            select(
                visible.c.card_id,
                revision.id,
                revision.lesson_id,
                revision.happened_at,
                revision.snapshot,
                previous.c.snapshot,
            )
            .select_from(visible)
            .join(revision, revision.lesson_id == visible.c.lesson_id)
            .join(previous, true())
            .where(
                revision.happened_at.between(now - HISTORY_WINDOW, now),
                revision.kind.in_(("updated", "cancelled", "deleted")),
            )
            .order_by(revision.happened_at.desc(), revision.id.desc(), visible.c.card_id.desc())
            .execution_options(yield_per=FEED_LIMIT)
        )
        changes: set[UUID] = set()
        history = await db.stream(revisions)

        try:
            async for card_id, revision_id, lesson_id, happened_at, after, before in history:
                if revision_id in changes or not (
                    _includes(before, card_id) and _includes(after, card_id)
                ):
                    continue

                conditions = after["conditions"]
                change = lesson_change(
                    revision_id=revision_id,
                    lesson_id=lesson_id,
                    card_id=card_id,
                    happened_at=happened_at,
                    title=conditions["title"] or conditions["subject"] or "Занятие",
                    previous_start=datetime.fromisoformat(before["conditions"]["starts_at"]),
                    starts_at=datetime.fromisoformat(conditions["starts_at"]),
                    was_cancelled=_cancelled(before, card_id),
                    cancelled=_cancelled(after, card_id),
                )

                if change is not None:
                    items.append(change)
                    changes.add(revision_id)

                    if len(changes) == FEED_LIMIT:
                        break
        finally:
            await history.close()

        return items

    async def _works(self, db: AsyncSession, actor: Actor, now: datetime) -> list[Notification]:
        scope = and_(
            ConnectionModel.account_id == actor.account_id,
            ConnectionModel.role == actor.role.value,
            ConnectionModel.card_id == WorkRow.card_id,
        )
        visible = (
            select(
                WorkRow.id,
                WorkRow.card_id,
                WorkRow.title,
                func.greatest(WorkRow.opens_at, WorkRow.created_at).label("available_at"),
            )
            .join(ConnectionModel, scope)
            .join(StudentCardModel, StudentCardModel.id == WorkRow.card_id)
            .where(
                ~StudentCardModel.archived, WorkRow.cancelled_at.is_(None), WorkRow.opens_at <= now
            )
            .subquery()
        )
        since = now - HISTORY_WINDOW
        issued = (
            select(visible)
            .where(visible.c.available_at >= since, visible.c.available_at <= now)
            .order_by(visible.c.available_at.desc(), visible.c.id.desc())
            .limit(FEED_LIMIT)
        )
        items = [
            Notification(
                f"work:{row.id}",
                NotificationKind.WORK_ASSIGNED,
                row.title,
                row.available_at,
                card_id=row.card_id,
                work_id=row.id,
            )
            for row in await db.execute(issued)
        ]
        result = WorkItemRow.test_review["published"]
        review = cast(result["published_at"].astext, DateTime(timezone=True))
        published = (
            select(
                visible.c.id,
                visible.c.card_id,
                visible.c.title,
                WorkItemRow.item_id,
                review,
                result["revision"].as_integer(),
            )
            .select_from(visible)
            .join(WorkItemRow, visible.c.id == WorkItemRow.work_id)
            .where(review >= since, review <= now)
            .order_by(review.desc(), visible.c.id.desc(), WorkItemRow.item_id.desc())
            .limit(FEED_LIMIT)
        )

        items.extend(
            Notification(
                f"result:{work_id}:{item_id}:{revision}",
                NotificationKind.RESULT_PUBLISHED,
                title,
                published_at,
                card_id=card_id,
                work_id=work_id,
            )
            for work_id, card_id, title, item_id, published_at, revision in await db.execute(
                published
            )
        )

        return items


def _lesson_recipients(actor: Actor):
    columns = (
        LessonRow.id.label("lesson_id"),
        LessonRow.title,
        LessonRow.subject,
        LessonRow.starts_at,
        LessonRow.deleted,
        LessonRow.cancelled,
        LessonRow.outcome,
    )

    if actor.role is Role.TEACHER:
        active = (
            select(LessonParticipantRow.lesson_id)
            .where(LessonParticipantRow.lesson_id == LessonRow.id, ~LessonParticipantRow.cancelled)
            .exists()
        )

        return (
            select(
                *columns,
                literal(None, type_=Uuid).label("card_id"),
                (~active).label("participation_cancelled"),
            )
            .where(LessonRow.teacher_id == actor.account_id)
            .subquery()
        )

    recipients = select(
        *columns,
        LessonParticipantRow.card_id,
        LessonParticipantRow.cancelled.label("participation_cancelled"),
    ).join(LessonParticipantRow, LessonParticipantRow.lesson_id == LessonRow.id)

    return (
        recipients.join(StudentCardModel, StudentCardModel.id == LessonParticipantRow.card_id)
        .join(ConnectionModel, ConnectionModel.card_id == StudentCardModel.id)
        .where(
            ~StudentCardModel.archived,
            ConnectionModel.account_id == actor.account_id,
            ConnectionModel.role == actor.role.value,
        )
        .subquery()
    )


def _includes(snapshot: LessonSnapshot, card_id: UUID | None) -> bool:
    return card_id is None or any(
        item["card_id"] == str(card_id) for item in snapshot["participants"]
    )


def _cancelled(snapshot: LessonSnapshot, card_id: UUID | None) -> bool:
    if snapshot["deleted"] or snapshot.get("cancelled", False):
        return True

    return any(
        item["card_id"] == str(card_id) and item.get("cancelled", False)
        for item in snapshot["participants"]
    )
