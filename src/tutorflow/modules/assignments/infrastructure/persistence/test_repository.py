"""Хранение вопросов и неизменяемых снимков с защищёнными ссылками на файлы."""

from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, insert, select
from sqlalchemy.dialects.postgresql import insert as upsert

from tutorflow.modules.assignments.application.contracts import Download
from tutorflow.modules.assignments.domain.tests import (
    AnswerType,
    BankQuestion,
    InteractiveTest,
    QuestionSpec,
    TestItem,
)
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.infrastructure.persistence.models import FileRow
from tutorflow.modules.assignments.infrastructure.persistence.repository import (
    PostgresAssignmentsRepository,
    to_file,
)
from tutorflow.modules.assignments.infrastructure.persistence.test_models import (
    InteractiveTestRow,
    QuestionCollectionRow,
    QuestionData,
    QuestionFileRow,
    QuestionRow,
    TestData,
    TestFileRow,
)


def encode_spec(spec: QuestionSpec) -> QuestionData:
    content = spec.content

    return {
        "content": {
            "text": content.text,
            "links": list(content.links),
            "file_ids": [str(file_id) for file_id in content.file_ids],
        }
        if content
        else None,
        "answer_type": spec.answer_type.value,
        "options": list(spec.options),
        "correct_indices": list(spec.correct_indices),
        "points": spec.points,
        "private_note": spec.private_note,
        "explanation": spec.explanation,
        "source": spec.source,
        "topic": spec.topic,
        "criteria": spec.criteria,
        "answer_key": spec.answer_key,
    }


def decode_spec(data: QuestionData) -> QuestionSpec:
    content = data["content"]

    return QuestionSpec(
        MaterialContent(
            content["text"],
            tuple(content["links"]),
            tuple(UUID(value) for value in content["file_ids"]),
        )
        if content
        else None,
        AnswerType(data["answer_type"]),
        tuple(data["options"]),
        tuple(data["correct_indices"]),
        data["points"],
        data["private_note"],
        data["explanation"],
        data.get("source"),
        data.get("topic"),
        data.get("criteria"),
        data.get("answer_key"),
    )


def encode_test_snapshot(test: InteractiveTest) -> TestData:
    return {
        "id": str(test.id),
        "teacher_id": str(test.teacher_id),
        "title": test.title,
        "items": [{"id": str(item.id), "spec": encode_spec(item.spec)} for item in test.items],
        "time_limit_seconds": test.time_limit_seconds,
        "shuffle": test.shuffle,
    }


def decode_test_snapshot(data: TestData) -> InteractiveTest:
    return InteractiveTest(
        UUID(data["id"]),
        UUID(data["teacher_id"]),
        data["title"],
        tuple(TestItem(UUID(item["id"]), decode_spec(item["spec"])) for item in data["items"]),
        data["time_limit_seconds"],
        data["shuffle"],
    )


def to_test(row: InteractiveTestRow) -> InteractiveTest:
    return decode_test_snapshot(
        {
            "id": str(row.id),
            "teacher_id": str(row.teacher_id),
            "title": row.title,
            "items": row.items,
            "time_limit_seconds": row.time_limit_seconds,
            "shuffle": row.shuffle,
        }
    )


class PostgresTestsRepository(PostgresAssignmentsRepository):
    async def find_question(
        self, teacher_id: UUID, question_id: UUID, *, lock: bool = False
    ) -> BankQuestion | None:
        row = await self.db.scalar(
            select(QuestionRow)
            .where(QuestionRow.id == question_id, QuestionRow.teacher_id == teacher_id)
            .with_for_update(read=not lock)
        )

        return (await self._questions([row]))[0] if row is not None else None

    async def list_questions(
        self,
        teacher_id: UUID,
        after_id: UUID | None,
        limit: int,
        query: str | None,
        tag: str | None,
        collection_id: UUID | None,
    ) -> list[BankQuestion]:
        statement = select(QuestionRow).where(QuestionRow.teacher_id == teacher_id)

        if after_id is not None:
            statement = statement.where(QuestionRow.id > after_id)

        if query is not None:
            statement = statement.where(QuestionRow.title.icontains(query, autoescape=True))

        if tag is not None:
            statement = statement.where(QuestionRow.tags.contains([tag]))

        if collection_id is not None:
            statement = statement.where(
                select(QuestionCollectionRow.question_id)
                .where(
                    QuestionCollectionRow.question_id == QuestionRow.id,
                    QuestionCollectionRow.teacher_id == teacher_id,
                    QuestionCollectionRow.collection_id == collection_id,
                )
                .exists()
            )

        rows = (
            await self.db.scalars(
                statement.order_by(QuestionRow.id).limit(limit).with_for_update(read=True)
            )
        ).all()

        return await self._questions(rows)

    async def _questions(self, rows: Sequence[QuestionRow]) -> list[BankQuestion]:
        if not rows:
            return []

        collections: dict[UUID, list[UUID]] = defaultdict(list)

        for question_id, collection_id in await self.db.execute(
            select(QuestionCollectionRow.question_id, QuestionCollectionRow.collection_id)
            .where(QuestionCollectionRow.question_id.in_([row.id for row in rows]))
            .order_by(QuestionCollectionRow.collection_id)
        ):
            collections[question_id].append(collection_id)

        return [
            BankQuestion(
                row.id,
                row.teacher_id,
                row.title,
                decode_spec(row.spec),
                tuple(row.tags),
                tuple(collections[row.id]),
            )
            for row in rows
        ]

    async def save_question(self, question: BankQuestion) -> None:
        values = dict(
            title=question.title, spec=encode_spec(question.spec), tags=list(question.tags)
        )
        statement = upsert(QuestionRow).values(
            id=question.id, teacher_id=question.teacher_id, **values
        )

        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[QuestionRow.id],
                set_=values,
                where=QuestionRow.teacher_id == question.teacher_id,
            )
        )
        await self.db.execute(
            delete(QuestionFileRow).where(
                QuestionFileRow.question_id == question.id,
                QuestionFileRow.teacher_id == question.teacher_id,
            )
        )
        await self.db.execute(
            delete(QuestionCollectionRow).where(
                QuestionCollectionRow.question_id == question.id,
                QuestionCollectionRow.teacher_id == question.teacher_id,
            )
        )

        content = question.spec.content

        assert content is not None

        if content.file_ids:
            await self.db.execute(
                insert(QuestionFileRow),
                [
                    dict(question_id=question.id, teacher_id=question.teacher_id, file_id=file_id)
                    for file_id in content.file_ids
                ],
            )

        if question.collection_ids:
            await self.db.execute(
                insert(QuestionCollectionRow),
                [
                    dict(
                        question_id=question.id,
                        teacher_id=question.teacher_id,
                        collection_id=collection_id,
                    )
                    for collection_id in question.collection_ids
                ],
            )

    async def delete_question(self, teacher_id: UUID, question_id: UUID) -> None:
        await self.db.execute(
            delete(QuestionRow).where(
                QuestionRow.teacher_id == teacher_id, QuestionRow.id == question_id
            )
        )

    async def find_test(
        self, teacher_id: UUID, test_id: UUID, *, lock: bool = False
    ) -> InteractiveTest | None:
        row = await self.db.scalar(
            select(InteractiveTestRow)
            .where(InteractiveTestRow.id == test_id, InteractiveTestRow.teacher_id == teacher_id)
            .with_for_update(read=not lock)
        )

        return to_test(row) if row is not None else None

    async def list_tests(
        self, teacher_id: UUID, after_id: UUID | None, limit: int, query: str | None = None
    ) -> list[InteractiveTest]:
        statement = select(InteractiveTestRow).where(InteractiveTestRow.teacher_id == teacher_id)

        if after_id is not None:
            statement = statement.where(InteractiveTestRow.id > after_id)

        if query is not None:
            statement = statement.where(InteractiveTestRow.title.icontains(query, autoescape=True))

        return [
            to_test(row)
            for row in await self.db.scalars(statement.order_by(InteractiveTestRow.id).limit(limit))
        ]

    async def save_test(self, test: InteractiveTest) -> None:
        snapshot = encode_test_snapshot(test)
        values = dict(
            title=snapshot["title"],
            items=snapshot["items"],
            time_limit_seconds=snapshot["time_limit_seconds"],
            shuffle=snapshot["shuffle"],
        )

        statement = upsert(InteractiveTestRow).values(
            id=test.id, teacher_id=test.teacher_id, **values
        )

        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[InteractiveTestRow.id],
                set_=values,
                where=InteractiveTestRow.teacher_id == test.teacher_id,
            )
        )
        await self.db.execute(
            delete(TestFileRow).where(
                TestFileRow.test_id == test.id, TestFileRow.teacher_id == test.teacher_id
            )
        )

        if test.file_ids:
            await self.db.execute(
                insert(TestFileRow),
                [
                    dict(test_id=test.id, teacher_id=test.teacher_id, file_id=file_id)
                    for file_id in test.file_ids
                ],
            )

    async def delete_test(self, teacher_id: UUID, test_id: UUID) -> None:
        await self.db.execute(
            delete(InteractiveTestRow).where(
                InteractiveTestRow.teacher_id == teacher_id, InteractiveTestRow.id == test_id
            )
        )

    async def find_test_download(
        self, teacher_id: UUID, test_id: UUID, file_id: UUID
    ) -> Download | None:
        row = (
            await self.db.execute(
                select(FileRow, FileRow.data)
                .join(
                    TestFileRow,
                    (FileRow.id == TestFileRow.file_id)
                    & (FileRow.teacher_id == TestFileRow.teacher_id),
                )
                .where(
                    FileRow.id == file_id,
                    FileRow.teacher_id == teacher_id,
                    TestFileRow.test_id == test_id,
                )
            )
        ).one_or_none()

        return Download(to_file(row[0]), row[1]) if row is not None else None

    async def find_question_download(
        self, teacher_id: UUID, question_id: UUID, file_id: UUID
    ) -> Download | None:
        row = (
            await self.db.execute(
                select(FileRow, FileRow.data)
                .join(
                    QuestionFileRow,
                    (FileRow.id == QuestionFileRow.file_id)
                    & (FileRow.teacher_id == QuestionFileRow.teacher_id),
                )
                .where(
                    FileRow.id == file_id,
                    FileRow.teacher_id == teacher_id,
                    QuestionFileRow.question_id == question_id,
                )
            )
        ).one_or_none()

        return Download(to_file(row[0]), row[1]) if row is not None else None
