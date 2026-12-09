"""PostgreSQL-хранилище личного банка с проверяемыми связями владельца."""

from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, insert, or_, select
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncSession

from tutorflow.modules.assignments.application.contracts import AssignmentOverview, Download
from tutorflow.modules.assignments.domain.entities import (
    Assignment,
    AssignmentCollection,
    MaterialFile,
)
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.infrastructure.persistence.models import (
    AssignmentCollectionRow,
    AssignmentFileRow,
    AssignmentRow,
    CollectionRow,
    FileRow,
)
from tutorflow.modules.assignments.infrastructure.persistence.test_models import (
    QuestionFileRow,
    TestFileRow,
)
from tutorflow.modules.assignments.infrastructure.persistence.work_models import WorkFileRow


def to_file(row: FileRow) -> MaterialFile:
    return MaterialFile(row.id, row.teacher_id, row.filename, row.media_type, row.size)


def to_collection(row: CollectionRow) -> AssignmentCollection:
    return AssignmentCollection(row.id, row.teacher_id, row.title)


class PostgresAssignmentsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def find_assignment(
        self, teacher_id: UUID, assignment_id: UUID, *, lock: bool = False
    ) -> AssignmentOverview | None:
        query = select(AssignmentRow).where(
            AssignmentRow.id == assignment_id, AssignmentRow.teacher_id == teacher_id
        )

        query = query.with_for_update(read=not lock)

        row = await self.db.scalar(query)

        if row is None:
            return None

        return (await self._overviews([row]))[0]

    async def list_assignments(
        self,
        teacher_id: UUID,
        after_id: UUID | None,
        limit: int,
        query: str | None,
        tag: str | None,
        collection_id: UUID | None,
    ) -> list[AssignmentOverview]:
        statement = select(AssignmentRow).where(AssignmentRow.teacher_id == teacher_id)

        if after_id is not None:
            statement = statement.where(AssignmentRow.id > after_id)

        if query is not None:
            statement = statement.where(AssignmentRow.title.icontains(query, autoescape=True))

        if tag is not None:
            statement = statement.where(AssignmentRow.tags.contains([tag]))

        if collection_id is not None:
            statement = statement.where(
                select(AssignmentCollectionRow.assignment_id)
                .where(
                    AssignmentCollectionRow.assignment_id == AssignmentRow.id,
                    AssignmentCollectionRow.teacher_id == teacher_id,
                    AssignmentCollectionRow.collection_id == collection_id,
                )
                .exists()
            )

        rows = (
            await self.db.scalars(
                statement.order_by(AssignmentRow.id).limit(limit).with_for_update(read=True)
            )
        ).all()

        return await self._overviews(rows)

    async def _overviews(self, rows: Sequence[AssignmentRow]) -> list[AssignmentOverview]:
        if not rows:
            return []

        ids = [row.id for row in rows]
        files: dict[UUID, list[MaterialFile]] = defaultdict(list)
        collections: dict[UUID, list[UUID]] = defaultdict(list)
        file_rows = await self.db.execute(
            select(AssignmentFileRow.assignment_id, FileRow)
            .join(
                FileRow,
                (FileRow.id == AssignmentFileRow.file_id)
                & (FileRow.teacher_id == AssignmentFileRow.teacher_id),
            )
            .where(AssignmentFileRow.assignment_id.in_(ids))
            .order_by(AssignmentFileRow.assignment_id, AssignmentFileRow.position)
        )

        for assignment_id, file in file_rows:
            files[assignment_id].append(to_file(file))

        collection_rows = await self.db.execute(
            select(AssignmentCollectionRow.assignment_id, AssignmentCollectionRow.collection_id)
            .where(AssignmentCollectionRow.assignment_id.in_(ids))
            .order_by(AssignmentCollectionRow.collection_id)
        )

        for assignment_id, collection_id in collection_rows:
            collections[assignment_id].append(collection_id)

        result: list[AssignmentOverview] = []

        for row in rows:
            attachments = tuple(files[row.id])
            assignment = Assignment(
                row.id,
                row.teacher_id,
                row.title,
                row.description,
                MaterialContent(row.text, tuple(row.links), tuple(file.id for file in attachments)),
                tuple(row.tags),
                tuple(collections[row.id]),
            )

            result.append(AssignmentOverview(assignment, attachments))

        return result

    async def save_assignment(self, assignment: Assignment) -> None:
        values = dict(
            title=assignment.title,
            description=assignment.description,
            text=assignment.content.text,
            links=list(assignment.content.links),
            tags=list(assignment.tags),
        )
        statement = upsert(AssignmentRow).values(
            id=assignment.id, teacher_id=assignment.teacher_id, **values
        )

        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[AssignmentRow.id],
                set_=values,
                where=AssignmentRow.teacher_id == assignment.teacher_id,
            )
        )
        await self.db.execute(
            delete(AssignmentFileRow).where(
                AssignmentFileRow.assignment_id == assignment.id,
                AssignmentFileRow.teacher_id == assignment.teacher_id,
            )
        )
        await self.db.execute(
            delete(AssignmentCollectionRow).where(
                AssignmentCollectionRow.assignment_id == assignment.id,
                AssignmentCollectionRow.teacher_id == assignment.teacher_id,
            )
        )

        if assignment.content.file_ids:
            await self.db.execute(
                insert(AssignmentFileRow),
                [
                    dict(
                        assignment_id=assignment.id,
                        teacher_id=assignment.teacher_id,
                        file_id=file_id,
                        position=position,
                    )
                    for position, file_id in enumerate(assignment.content.file_ids)
                ],
            )

        if assignment.collection_ids:
            await self.db.execute(
                insert(AssignmentCollectionRow),
                [
                    dict(
                        assignment_id=assignment.id,
                        teacher_id=assignment.teacher_id,
                        collection_id=collection_id,
                    )
                    for collection_id in assignment.collection_ids
                ],
            )

    async def delete_assignment(self, teacher_id: UUID, assignment_id: UUID) -> None:
        await self.db.execute(
            delete(AssignmentRow).where(
                AssignmentRow.id == assignment_id, AssignmentRow.teacher_id == teacher_id
            )
        )

    async def find_collection(
        self, teacher_id: UUID, collection_id: UUID, *, lock: bool = False
    ) -> AssignmentCollection | None:
        query = select(CollectionRow).where(
            CollectionRow.id == collection_id, CollectionRow.teacher_id == teacher_id
        )

        if lock:
            query = query.with_for_update()

        row = await self.db.scalar(query)

        return to_collection(row) if row is not None else None

    async def find_collections(
        self, teacher_id: UUID, collection_ids: tuple[UUID, ...], *, lock: bool
    ) -> dict[UUID, AssignmentCollection]:
        if not collection_ids:
            return {}

        query = (
            select(CollectionRow)
            .where(CollectionRow.id.in_(collection_ids), CollectionRow.teacher_id == teacher_id)
            .order_by(CollectionRow.id)
        )

        if lock:
            query = query.with_for_update()

        return {row.id: to_collection(row) for row in await self.db.scalars(query)}

    async def list_collections(
        self, teacher_id: UUID, after_id: UUID | None, limit: int
    ) -> list[AssignmentCollection]:
        query = select(CollectionRow).where(CollectionRow.teacher_id == teacher_id)

        if after_id is not None:
            query = query.where(CollectionRow.id > after_id)

        return [
            to_collection(row)
            for row in await self.db.scalars(query.order_by(CollectionRow.id).limit(limit))
        ]

    async def save_collection(self, collection: AssignmentCollection) -> None:
        statement = upsert(CollectionRow).values(
            id=collection.id, teacher_id=collection.teacher_id, title=collection.title
        )

        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[CollectionRow.id],
                set_={"title": collection.title},
                where=CollectionRow.teacher_id == collection.teacher_id,
            )
        )

    async def delete_collection(self, teacher_id: UUID, collection_id: UUID) -> None:
        await self.db.execute(
            delete(CollectionRow).where(
                CollectionRow.id == collection_id, CollectionRow.teacher_id == teacher_id
            )
        )

    async def list_files(
        self, teacher_id: UUID, file_ids: tuple[UUID, ...], *, lock: bool = False
    ) -> tuple[MaterialFile, ...]:
        if not file_ids:
            return ()

        query = (
            select(FileRow)
            .where(FileRow.teacher_id == teacher_id, FileRow.id.in_(file_ids))
            .order_by(FileRow.id)
        )

        if lock:
            query = query.with_for_update()

        rows = {row.id: to_file(row) for row in await self.db.scalars(query)}

        return tuple(rows[file_id] for file_id in file_ids if file_id in rows)

    async def save_file(self, file: MaterialFile, data: bytes) -> None:
        await self.db.execute(
            insert(FileRow).values(
                id=file.id,
                teacher_id=file.teacher_id,
                filename=file.filename,
                media_type=file.media_type,
                size=file.size,
                data=data,
            )
        )

    async def find_download(
        self, teacher_id: UUID, assignment_id: UUID, file_id: UUID
    ) -> Download | None:
        row = (
            await self.db.execute(
                select(FileRow, FileRow.data)
                .join(
                    AssignmentFileRow,
                    (FileRow.id == AssignmentFileRow.file_id)
                    & (FileRow.teacher_id == AssignmentFileRow.teacher_id),
                )
                .where(
                    FileRow.id == file_id,
                    FileRow.teacher_id == teacher_id,
                    AssignmentFileRow.assignment_id == assignment_id,
                )
            )
        ).one_or_none()

        return Download(to_file(row[0]), row[1]) if row is not None else None

    async def file_in_use(self, teacher_id: UUID, file_id: UUID) -> bool:
        return bool(
            await self.db.scalar(
                select(
                    or_(
                        *(
                            select(row.file_id)
                            .where(row.teacher_id == teacher_id, row.file_id == file_id)
                            .exists()
                            for row in (
                                AssignmentFileRow,
                                QuestionFileRow,
                                TestFileRow,
                                WorkFileRow,
                            )
                        )
                    )
                )
            )
        )

    async def delete_file(self, teacher_id: UUID, file_id: UUID) -> None:
        await self.db.execute(
            delete(FileRow).where(FileRow.id == file_id, FileRow.teacher_id == teacher_id)
        )
