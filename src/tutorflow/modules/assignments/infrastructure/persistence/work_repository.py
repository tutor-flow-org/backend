"""Транзакционные операции индивидуальных назначений и неизменяемых снимков."""

from collections import defaultdict
from collections.abc import Iterator, Sequence
from datetime import datetime
from itertools import batched
from uuid import UUID

from sqlalchemy import DateTime, delete, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from tutorflow.modules.assignments.application.contracts import Download
from tutorflow.modules.assignments.application.work_contracts import MaterialMark
from tutorflow.modules.assignments.domain.attempts import TestAttempt
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.reviews import PublishedReview, TestReview
from tutorflow.modules.assignments.domain.tests import InteractiveTest
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.domain.work import MaterialSnapshot, Work, WorkItem
from tutorflow.modules.assignments.infrastructure.persistence.models import FileRow
from tutorflow.modules.assignments.infrastructure.persistence.repository import to_file
from tutorflow.modules.assignments.infrastructure.persistence.test_repository import (
    PostgresTestsRepository,
    decode_test_snapshot,
    encode_test_snapshot,
)
from tutorflow.modules.assignments.infrastructure.persistence.work_models import (
    MaterialData,
    MaterialMarkRow,
    TestAttemptData,
    TestReviewData,
    WorkFileRow,
    WorkItemData,
    WorkItemRow,
    WorkRow,
)


WORK_INSERT_BATCH_SIZE = 100
FILE_INSERT_BATCH_SIZE = 1000


def encode_item(item: WorkItem) -> tuple[str, WorkItemData]:
    snapshot = item.snapshot

    if isinstance(snapshot, InteractiveTest):
        data = encode_test_snapshot(snapshot)
        data["paper"] = item.paper

        return "test", data

    material: MaterialData = {
        "title": snapshot.title,
        "description": snapshot.description,
        "text": snapshot.content.text,
        "links": list(snapshot.content.links),
        "file_ids": [str(file_id) for file_id in snapshot.file_ids],
    }

    return "material", material


def decode_attempt(data: TestAttemptData | None) -> TestAttempt | None:
    if data is None:
        return None

    return TestAttempt(
        UUID(data["student_id"]),
        tuple(UUID(value) for value in data["question_order"]),
        datetime.fromisoformat(data["expires_at"]) if data["expires_at"] is not None else None,
        {
            UUID(key): value if isinstance(value, str) else tuple(value)
            for key, value in data["answers"].items()
        },
        data["revision"],
        datetime.fromisoformat(data["submitted_at"]) if data["submitted_at"] is not None else None,
        normalized_keys=data.get("normalized_keys", False),
    )


def decode_review(data: TestReviewData | None) -> TestReview | None:
    if data is None:
        return None

    saved = data["published"]
    published = (
        PublishedReview(
            {UUID(key): points for key, points in saved["points"].items()},
            saved["comment"],
            datetime.fromisoformat(saved["published_at"]),
            saved["revision"],
            {UUID(k): v for k, v in saved.get("comments", {}).items()},
            {UUID(k): v for k, v in saved.get("topics", {}).items()},
        )
        if saved is not None
        else None
    )

    return TestReview(
        {UUID(key): points for key, points in data["manual_points"].items()},
        data["comment"],
        data["revision"],
        published,
        {UUID(k): v for k, v in data.get("comments", {}).items()},
        {UUID(k): v for k, v in data.get("topics", {}).items()},
    )


def decode_item(row: WorkItemRow) -> WorkItem:
    data = row.snapshot

    if "items" in data:
        if row.kind != "test":
            raise ValueError("Неверный тип снимка работы")

        return WorkItem(
            row.item_id,
            decode_test_snapshot(data),
            row.started_at,
            decode_attempt(row.test_attempt),
            decode_review(row.test_review),
            data.get("paper", False),
        )

    if row.kind != "material":
        raise ValueError("Неверный тип снимка работы")

    return WorkItem(
        row.item_id,
        MaterialSnapshot(
            data["title"],
            data["description"],
            MaterialContent(
                data["text"], tuple(data["links"]), tuple(UUID(value) for value in data["file_ids"])
            ),
        ),
        row.started_at,
    )


class PostgresWorkRepository(PostgresTestsRepository):
    async def material_marks(
        self, student_id: UUID, work_ids: list[UUID]
    ) -> dict[UUID, dict[UUID, MaterialMark]]:
        if not work_ids:
            return {}

        rows = await self.db.scalars(
            select(MaterialMarkRow).where(
                MaterialMarkRow.student_id == student_id, MaterialMarkRow.work_id.in_(work_ids)
            )
        )
        result: dict[UUID, dict[UUID, MaterialMark]] = defaultdict(dict)

        for row in rows:
            result[row.work_id][row.item_id] = MaterialMark(row.opened, row.favorite)

        return result

    async def mark_material(
        self, student_id: UUID, work_id: UUID, item_id: UUID, opened: bool, favorite: bool | None
    ) -> None:
        changes: dict[str, bool] = {}

        if opened:
            changes["opened"] = True

        if favorite is not None:
            changes["favorite"] = favorite

        await self.db.execute(
            pg_insert(MaterialMarkRow)
            .values(
                student_id=student_id,
                work_id=work_id,
                item_id=item_id,
                opened=opened,
                favorite=bool(favorite),
            )
            .on_conflict_do_update(
                index_elements=["work_id", "item_id", "student_id"], set_=changes
            )
        )

    async def _works(self, rows: Sequence[WorkRow]) -> list[Work]:
        if not rows:
            return []

        items: dict[UUID, list[WorkItem]] = defaultdict(list)
        item_rows = await self.db.scalars(
            select(WorkItemRow)
            .where(WorkItemRow.work_id.in_([row.id for row in rows]))
            .order_by(WorkItemRow.work_id, WorkItemRow.position)
        )

        for item in item_rows:
            items[item.work_id].append(decode_item(item))

        return [
            Work(
                row.id,
                row.batch_id,
                row.teacher_id,
                row.card_id,
                row.lesson_id,
                row.title,
                row.created_at,
                row.opens_at,
                row.due_at,
                row.allow_late,
                tuple(items[row.id]),
                row.cancelled_at,
                row.subject,
                row.library_only,
            )
            for row in rows
        ]

    async def add_works(self, works: list[Work]) -> None:
        for batch in batched(works, WORK_INSERT_BATCH_SIZE, strict=False):
            await self.db.execute(
                insert(WorkRow),
                [
                    dict(
                        id=work.id,
                        batch_id=work.batch_id,
                        teacher_id=work.teacher_id,
                        card_id=work.card_id,
                        lesson_id=work.lesson_id,
                        subject=work.subject,
                        library_only=work.library_only,
                        title=work.title,
                        created_at=work.created_at,
                        opens_at=work.opens_at,
                        due_at=work.due_at,
                        allow_late=work.allow_late,
                        cancelled_at=work.cancelled_at,
                    )
                    for work in batch
                ],
            )


        def item_rows() -> Iterator[dict[str, object]]:
            for work in works:
                for position, item in enumerate(work.items):
                    kind, snapshot = encode_item(item)

                    yield dict(
                        work_id=work.id,
                        item_id=item.id,
                        teacher_id=work.teacher_id,
                        position=position,
                        kind=kind,
                        snapshot=snapshot,
                        started_at=item.started_at,
                    )


        def file_rows() -> Iterator[dict[str, UUID]]:
            for work in works:
                for item in work.items:
                    for file_id in item.file_ids:
                        yield dict(
                            work_id=work.id,
                            item_id=item.id,
                            teacher_id=work.teacher_id,
                            file_id=file_id,
                        )


        for batch in batched(item_rows(), WORK_INSERT_BATCH_SIZE, strict=False):
            await self.db.execute(insert(WorkItemRow), list(batch))

        for batch in batched(file_rows(), FILE_INSERT_BATCH_SIZE, strict=False):
            await self.db.execute(insert(WorkFileRow), list(batch))

    async def find_work(
        self, teacher_id: UUID, work_id: UUID, *, lock: bool = False
    ) -> Work | None:
        row = await self.db.scalar(
            select(WorkRow)
            .where(WorkRow.id == work_id, WorkRow.teacher_id == teacher_id)
            .with_for_update(read=not lock)
        )

        return (await self._works([row]))[0] if row is not None else None

    async def find_history_item(
        self, teacher_id: UUID, work_id: UUID, item_id: UUID
    ) -> WorkItem | None:
        row = await self.db.scalar(
            select(WorkItemRow).where(
                WorkItemRow.teacher_id == teacher_id,
                WorkItemRow.work_id == work_id,
                WorkItemRow.item_id == item_id,
            )
        )

        return decode_item(row) if row is not None else None

    async def list_works(
        self,
        teacher_id: UUID,
        after_id: UUID | None,
        limit: int,
        card_id: UUID | None,
        lesson_id: UUID | None,
        batch_id: UUID | None,
    ) -> list[Work]:
        query = select(WorkRow).where(WorkRow.teacher_id == teacher_id)

        if after_id is not None:
            query = query.where(WorkRow.id > after_id)

        if card_id is not None:
            query = query.where(WorkRow.card_id == card_id)

        if lesson_id is not None:
            query = query.where(WorkRow.lesson_id == lesson_id)

        if batch_id is not None:
            query = query.where(WorkRow.batch_id == batch_id)

        rows = (
            await self.db.scalars(
                query.order_by(WorkRow.id).limit(limit).with_for_update(read=True)
            )
        ).all()

        return await self._works(rows)

    async def list_for_review(
        self, teacher_id: UUID, after_id: UUID | None, limit: int, now: datetime, pending: bool
    ) -> list[Work]:
        attempt = WorkItemRow.test_attempt
        expiry = attempt["expires_at"].as_string().cast(DateTime(timezone=True))
        submitted = or_(
            attempt["submitted_at"].as_string().is_not(None),
            (expiry <= now) & (WorkRow.cancelled_at.is_(None) | (expiry <= WorkRow.cancelled_at)),
        )
        review = WorkItemRow.test_review
        published_revision = review["published"]["revision"].as_integer()
        candidates = select(WorkItemRow.item_id).where(
            WorkItemRow.work_id == WorkRow.id,
            WorkItemRow.teacher_id == teacher_id,
            submitted,
        )

        if pending:
            candidates = candidates.where(
                published_revision.is_(None)
                | (published_revision != review["revision"].as_integer())
            )

        query = select(WorkRow).where(WorkRow.teacher_id == teacher_id, candidates.exists())

        if after_id is not None:
            query = query.where(WorkRow.id > after_id)

        rows = (await self.db.scalars(query.order_by(WorkRow.id).limit(limit))).all()

        return await self._works(rows)

    async def list_published_results(
        self, teacher_id: UUID, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[Work]:
        published = select(WorkItemRow.item_id).where(
            WorkItemRow.work_id == WorkRow.id,
            WorkItemRow.teacher_id == teacher_id,
            WorkItemRow.test_review["published"]["revision"].as_integer().is_not(None),
        )
        query = select(WorkRow).where(
            WorkRow.teacher_id == teacher_id, WorkRow.card_id == card_id, published.exists()
        )

        if after_id is not None:
            query = query.where(WorkRow.id > after_id)

        rows = (await self.db.scalars(query.order_by(WorkRow.id).limit(limit))).all()

        return await self._works(rows)

    async def batch_cards(self, teacher_id: UUID, batch_id: UUID) -> tuple[UUID, ...]:
        return tuple(
            await self.db.scalars(
                select(WorkRow.card_id)
                .where(WorkRow.teacher_id == teacher_id, WorkRow.batch_id == batch_id)
                .order_by(WorkRow.card_id)
            )
        )

    async def lock_batch(
        self, teacher_id: UUID, batch_id: UUID, card_ids: tuple[UUID, ...]
    ) -> list[Work]:
        rows = (
            await self.db.scalars(
                select(WorkRow)
                .where(
                    WorkRow.teacher_id == teacher_id,
                    WorkRow.batch_id == batch_id,
                    WorkRow.card_id.in_(card_ids),
                )
                .order_by(WorkRow.card_id)
                .with_for_update()
            )
        ).all()

        return await self._works(rows)

    async def save_work_deadline(self, work: Work) -> None:
        await self.db.execute(
            update(WorkRow)
            .where(WorkRow.id == work.id, WorkRow.teacher_id == work.teacher_id)
            .values(due_at=work.due_at, allow_late=work.allow_late)
        )

    async def save_work_item(self, work: Work, item: WorkItem) -> None:
        kind, snapshot = encode_item(item)
        updated = await self.db.scalar(
            update(WorkItemRow)
            .where(
                WorkItemRow.work_id == work.id,
                WorkItemRow.item_id == item.id,
                WorkItemRow.teacher_id == work.teacher_id,
                WorkItemRow.started_at.is_(None),
            )
            .values(kind=kind, snapshot=snapshot)
            .returning(WorkItemRow.item_id)
        )

        if updated is None:
            raise AssignmentError("work_conflict")

        await self.db.execute(
            delete(MaterialMarkRow).where(
                MaterialMarkRow.work_id == work.id, MaterialMarkRow.item_id == item.id
            )
        )
        await self.db.execute(
            delete(WorkFileRow).where(
                WorkFileRow.work_id == work.id,
                WorkFileRow.item_id == item.id,
                WorkFileRow.teacher_id == work.teacher_id,
            )
        )

        if item.file_ids:
            await self.db.execute(
                insert(WorkFileRow),
                [
                    dict(
                        work_id=work.id,
                        item_id=item.id,
                        teacher_id=work.teacher_id,
                        file_id=file_id,
                    )
                    for file_id in item.file_ids
                ],
            )

    async def save_test_attempt(self, work: Work, item: WorkItem) -> None:
        attempt = item.attempt

        assert attempt is not None

        data: TestAttemptData = {
            "student_id": str(attempt.student_id),
            "question_order": [str(question_id) for question_id in attempt.question_order],
            "expires_at": attempt.expires_at.isoformat() if attempt.expires_at else None,
            "answers": {
                str(key): answer if isinstance(answer, str) else list(answer)
                for key, answer in attempt.answers.items()
            },
            "revision": attempt.revision,
            "normalized_keys": attempt.normalized_keys,
            "submitted_at": attempt.submitted_at.isoformat() if attempt.submitted_at else None,
        }

        await self.db.execute(
            update(WorkItemRow)
            .where(
                WorkItemRow.work_id == work.id,
                WorkItemRow.item_id == item.id,
                WorkItemRow.teacher_id == work.teacher_id,
            )
            .values(started_at=item.started_at, test_attempt=data)
        )

    async def save_pages(self, work: Work, item: WorkItem, pages: tuple[str, ...]) -> None:
        await self.db.execute(
            update(WorkItemRow)
            .where(
                WorkItemRow.work_id == work.id,
                WorkItemRow.item_id == item.id,
                WorkItemRow.teacher_id == work.teacher_id,
            )
            .values(paper_pages=list(pages))
        )

    async def pages(self, work: Work, item: WorkItem) -> list[str]:
        return (
            await self.db.scalar(
                select(WorkItemRow.paper_pages).where(
                    WorkItemRow.work_id == work.id,
                    WorkItemRow.item_id == item.id,
                    WorkItemRow.teacher_id == work.teacher_id,
                )
            )
            or []
        )

    async def save_test_review(self, work: Work, item: WorkItem) -> None:
        review = item.review

        assert review is not None

        published = review.published
        data: TestReviewData = {
            "manual_points": {str(key): points for key, points in review.manual_points.items()},
            "comment": review.comment,
            "comments": {str(key): value for key, value in review.comments.items()},
            "topics": {str(key): value for key, value in review.topics.items()},
            "revision": review.revision,
            "published": {
                "points": {str(key): points for key, points in published.points.items()},
                "comment": published.comment,
                "comments": {str(key): value for key, value in published.comments.items()},
                "topics": {str(key): value for key, value in published.topics.items()},
                "published_at": published.published_at.isoformat(),
                "revision": published.revision,
            }
            if published is not None
            else None,
        }

        await self.db.execute(
            update(WorkItemRow)
            .where(
                WorkItemRow.work_id == work.id,
                WorkItemRow.item_id == item.id,
                WorkItemRow.teacher_id == work.teacher_id,
            )
            .values(test_review=data)
        )

    async def cancel_work(self, work: Work) -> None:
        await self.db.execute(
            update(WorkRow)
            .where(WorkRow.id == work.id, WorkRow.teacher_id == work.teacher_id)
            .values(cancelled_at=work.cancelled_at)
        )

    async def delete_work(self, work: Work) -> None:
        await self.db.execute(
            delete(WorkRow).where(WorkRow.id == work.id, WorkRow.teacher_id == work.teacher_id)
        )

    async def find_work_download(
        self, teacher_id: UUID, work_id: UUID, item_id: UUID, file_id: UUID
    ) -> Download | None:
        row = (
            await self.db.execute(
                select(FileRow, FileRow.data)
                .join(
                    WorkFileRow,
                    (FileRow.id == WorkFileRow.file_id)
                    & (FileRow.teacher_id == WorkFileRow.teacher_id),
                )
                .where(
                    FileRow.id == file_id,
                    FileRow.teacher_id == teacher_id,
                    WorkFileRow.work_id == work_id,
                    WorkFileRow.item_id == item_id,
                )
            )
        ).one_or_none()

        return Download(to_file(row[0]), row[1]) if row is not None else None
