"""PostgreSQL-хранение серий, экземпляров и ограниченной истории изменений."""

from datetime import datetime
from itertools import batched
from uuid import UUID

from sqlalchemy import Select, delete, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tutorflow.modules.scheduling.application.series_contracts import (
    OccurrenceState,
    PreparedOccurrence,
    SavedSeriesRequest,
    SeriesRevision,
)
from tutorflow.modules.scheduling.domain.exceptions import LessonError
from tutorflow.modules.scheduling.domain.series import LessonSeries, SeriesOccurrence
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_models import LessonRow
from tutorflow.modules.scheduling.infrastructure.persistence.lesson_repository import (
    PostgresLessonsRepository,
)
from tutorflow.modules.scheduling.infrastructure.persistence.series_models import (
    SeriesMemberRow,
    SeriesOccurrenceRow,
    SeriesResponseOverrideRow,
    SeriesRevisionRow,
    SeriesRow,
)
from tutorflow.modules.scheduling.infrastructure.persistence.series_snapshots import (
    series_from_snapshot,
    series_snapshot,
)


class PostgresSeriesRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.lessons = PostgresLessonsRepository(db)

    async def find(
        self, series_id: UUID, teacher_id: UUID, *, lock: bool = False
    ) -> LessonSeries | None:
        query = (
            select(SeriesRow)
            .where(SeriesRow.id == series_id, SeriesRow.teacher_id == teacher_id)
            .execution_options(populate_existing=True)
        )

        if lock:
            query = query.with_for_update()

        row = await self.db.scalar(query)

        return series_from_snapshot(row.snapshot) if row else None

    async def find_request(self, teacher_id: UUID, request_id: UUID) -> SavedSeriesRequest | None:
        row = await self.db.scalar(
            select(SeriesRow).where(
                SeriesRow.teacher_id == teacher_id, SeriesRow.request_id == request_id
            )
        )

        return (
            SavedSeriesRequest(row.fingerprint, series_from_snapshot(row.snapshot)) if row else None
        )

    async def add(self, series: LessonSeries, request_id: UUID | None, fingerprint: str) -> bool:
        inserted = await self.db.scalar(
            insert(SeriesRow)
            .values(
                id=series.id,
                teacher_id=series.teacher_id,
                version=series.version,
                request_id=request_id,
                fingerprint=fingerprint,
                snapshot=series_snapshot(series),
            )
            .on_conflict_do_nothing()
            .returning(SeriesRow.id)
        )

        if inserted is None:
            return False

        await self.save_members(series)

        return True

    async def save(self, series: LessonSeries) -> None:
        await self.db.execute(
            update(SeriesRow)
            .where(SeriesRow.id == series.id, SeriesRow.teacher_id == series.teacher_id)
            .values(version=series.version, snapshot=series_snapshot(series))
        )
        await self.save_members(series)

    async def save_members(self, series: LessonSeries) -> None:
        cards = {
            part.card_id for segment in series.segments for part in segment.template.participants
        }

        await self.db.execute(delete(SeriesMemberRow).where(SeriesMemberRow.series_id == series.id))

        if cards:
            await self.db.execute(
                insert(SeriesMemberRow).values(
                    [dict(series_id=series.id, card_id=card_id) for card_id in sorted(cards)]
                )
            )

    async def list_series(
        self,
        teacher_id: UUID,
        limit: int,
        after_id: UUID | None = None,
        card_id: UUID | None = None,
    ) -> list[LessonSeries]:
        query = select(SeriesRow).where(SeriesRow.teacher_id == teacher_id)

        if card_id is not None:
            query = query.join(SeriesMemberRow, SeriesMemberRow.series_id == SeriesRow.id).where(
                SeriesMemberRow.card_id == card_id
            )

        if after_id is not None:
            query = query.where(SeriesRow.id > after_id)

        rows = await self.db.scalars(query.order_by(SeriesRow.id).limit(limit))

        return [series_from_snapshot(row.snapshot) for row in rows]

    async def occurrences(
        self,
        series_id: UUID,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 1001,
    ) -> list[SeriesOccurrence]:
        query = self.occurrence_query(series_id, start, end, limit)
        rows = (await self.db.execute(query.execution_options(populate_existing=True))).all()
        lessons = await self.lessons.hydrate([row[1] for row in rows])

        return [
            SeriesOccurrence(
                series_id,
                row[0].segment_id,
                row[0].local_date,
                lesson,
                row[0].customized,
                row[0].suppressed,
            )
            for row, lesson in zip(rows, lessons, strict=True)
        ]

    @staticmethod
    def occurrence_query(
        series_id: UUID, start: datetime | None, end: datetime | None, limit: int
    ) -> Select[SeriesOccurrenceRow, LessonRow]:
        query = (
            select(SeriesOccurrenceRow, LessonRow)
            .join(LessonRow, LessonRow.id == SeriesOccurrenceRow.lesson_id)
            .where(
                SeriesOccurrenceRow.series_id == series_id, SeriesOccurrenceRow.retired.is_(False)
            )
        )

        if start is not None:
            query = query.where(
                or_(
                    LessonRow.starts_at + LessonRow.duration_minutes * text("interval '1 minute'")
                    > start,
                    SeriesOccurrenceRow.local_date >= start.date(),
                )
            )

        if end is not None:
            query = query.where(
                or_(LessonRow.starts_at < end, SeriesOccurrenceRow.local_date <= end.date())
            )

        return query.order_by(SeriesOccurrenceRow.local_date, SeriesOccurrenceRow.lesson_id).limit(
            limit
        )

    async def preparation_state(
        self, series: LessonSeries, start: datetime, end: datetime, limit: int
    ) -> list[OccurrenceState] | None:
        query = self.occurrence_query(series.id, start, end, limit).with_only_columns(
            SeriesOccurrenceRow.lesson_id,
            SeriesOccurrenceRow.segment_id,
            SeriesOccurrenceRow.local_date,
            LessonRow.starts_at,
            SeriesOccurrenceRow.customized,
            SeriesOccurrenceRow.suppressed,
        )
        states = [OccurrenceState(*row) for row in await self.db.execute(query)]
        # Версии монотонны: если версия после чтения совпала с исходной,
        # снимок серии не менялся во время чтения состояний экземпляров.
        version = await self.db.scalar(
            select(SeriesRow.version).where(
                SeriesRow.id == series.id, SeriesRow.teacher_id == series.teacher_id
            )
        )

        return states if version == series.version else None

    async def link(self, occurrence: SeriesOccurrence) -> None:
        await self.db.execute(
            insert(SeriesOccurrenceRow).values(
                lesson_id=occurrence.lesson.id,
                series_id=occurrence.series_id,
                segment_id=occurrence.segment_id,
                local_date=occurrence.local_date,
                customized=occurrence.customized,
                suppressed=occurrence.suppressed,
            )
        )

    async def add_prepared(self, items: list[PreparedOccurrence]) -> None:
        unique: dict[UUID, PreparedOccurrence] = {}

        for item in items:
            unique.setdefault(item.occurrence.lesson.id, item)

        inserted = await self.lessons.add_prepared(
            [(item.occurrence.lesson, item.fingerprint) for item in unique.values()]
        )
        selected = [item for key, item in unique.items() if key in inserted]

        for batch in batched(selected, 100, strict=False):
            await self.db.execute(
                insert(SeriesOccurrenceRow).values(
                    [
                        dict(
                            lesson_id=item.occurrence.lesson.id,
                            series_id=item.occurrence.series_id,
                            segment_id=item.occurrence.segment_id,
                            local_date=item.occurrence.local_date,
                            customized=item.occurrence.customized,
                            suppressed=item.occurrence.suppressed,
                        )
                        for item in batch
                    ]
                )
            )

        await self.lessons.append_revisions([item.revision for item in selected])

    async def set_suppressed(self, lesson_id: UUID, suppressed: bool) -> None:
        await self.db.execute(
            update(SeriesOccurrenceRow)
            .where(SeriesOccurrenceRow.lesson_id == lesson_id)
            .values(suppressed=suppressed)
        )

    async def response_overrides(self, series_id: UUID, card_id: UUID) -> set[UUID]:
        rows = await self.db.scalars(
            select(SeriesResponseOverrideRow.lesson_id)
            .join(
                SeriesOccurrenceRow,
                SeriesOccurrenceRow.lesson_id == SeriesResponseOverrideRow.lesson_id,
            )
            .where(
                SeriesOccurrenceRow.series_id == series_id,
                SeriesResponseOverrideRow.card_id == card_id,
            )
        )

        return set(rows)

    async def append_revision(self, revision: SeriesRevision) -> None:
        self.db.add(
            SeriesRevisionRow(
                id=revision.id,
                series_id=revision.series.id,
                actor_id=revision.actor_id,
                happened_at=revision.happened_at,
                kind=revision.kind,
                snapshot=series_snapshot(revision.series),
            )
        )

        await self.db.flush()

    async def history(
        self, series_id: UUID, after_id: UUID | None, limit: int
    ) -> list[SeriesRevision]:
        query = select(SeriesRevisionRow).where(SeriesRevisionRow.series_id == series_id)

        if after_id is not None:
            sequence = await self.db.scalar(
                select(SeriesRevisionRow.sequence).where(
                    SeriesRevisionRow.id == after_id, SeriesRevisionRow.series_id == series_id
                )
            )

            if sequence is None:
                raise LessonError("invalid_lesson_cursor")

            query = query.where(SeriesRevisionRow.sequence > sequence)

        rows = await self.db.scalars(query.order_by(SeriesRevisionRow.sequence).limit(limit))

        return [
            SeriesRevision(
                row.id, row.actor_id, row.happened_at, row.kind, series_from_snapshot(row.snapshot)
            )
            for row in rows
        ]

    async def set_customized(self, lesson_id: UUID, customized: bool) -> None:
        await self.db.execute(
            update(SeriesOccurrenceRow)
            .where(SeriesOccurrenceRow.lesson_id == lesson_id)
            .values(customized=customized)
        )

    async def retire(self, lesson_id: UUID) -> None:
        await self.db.execute(
            update(SeriesOccurrenceRow)
            .where(SeriesOccurrenceRow.lesson_id == lesson_id)
            .values(retired=True, suppressed=False)
        )
