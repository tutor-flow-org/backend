"""Сценарии банка вопросов, черновиков тестов и независимых снимков."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from uuid import UUID, uuid4

from tutorflow.modules.assignments.application.bank import (
    lock_collections,
    owned_collection,
    require_page_size,
    require_teacher,
)
from tutorflow.modules.assignments.application.contracts import Download
from tutorflow.modules.assignments.application.exam import ExamPage
from tutorflow.modules.assignments.application.test_contracts import (
    QuestionDraft,
    TestDraft,
    TestsRepository,
    TestsUnitOfWork,
)
from tutorflow.modules.assignments.domain.entities import Assignment
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.tests import (
    DEFAULT_QUESTION_TITLE,
    DEFAULT_TEST_TITLE,
    MAX_QUESTIONS,
    BankQuestion,
    InteractiveTest,
    TestItem,
)
from tutorflow.modules.assignments.domain.values import (
    MAX_COLLECTIONS,
    TITLE_MAX_LENGTH,
    clean_text,
    normalize_tag,
    unique_ids,
)
from tutorflow.modules.identity import Actor


async def owned_question(
    repository: TestsRepository, actor: Actor, question_id: UUID, *, lock: bool = False
) -> BankQuestion:
    require_teacher(actor)

    question = await repository.find_question(actor.account_id, question_id, lock=lock)

    if question is None:
        raise AssignmentError("assignment_question_not_found")

    return question


async def owned_test(
    repository: TestsRepository, actor: Actor, test_id: UUID, *, lock: bool = False
) -> InteractiveTest:
    require_teacher(actor)

    test = await repository.find_test(actor.account_id, test_id, lock=lock)

    if test is None:
        raise AssignmentError("assignment_test_not_found")

    return test


async def require_files(
    repository: TestsRepository, teacher_id: UUID, file_ids: tuple[UUID, ...]
) -> None:
    if len(await repository.list_files(teacher_id, file_ids, lock=True)) != len(file_ids):
        raise AssignmentError("assignment_file_not_found")


class TestService:
    def __init__(
        self,
        persistence: TestsUnitOfWork,
        source: Callable[[int, int], Awaitable[ExamPage]] | None = None,
    ) -> None:
        self.persistence = persistence
        self.source = source

    async def exam_page(self, actor: Actor, number: int, page: int) -> ExamPage:
        require_teacher(actor)

        if self.source is None:
            raise AssignmentError("exam_unavailable")

        return await self.source(number, page)

    async def create_question(self, actor: Actor, draft: QuestionDraft) -> BankQuestion:
        require_teacher(actor)

        async with self.persistence.transaction() as repository:
            return await self._save_question(repository, actor, uuid4(), draft)

    async def update_question(
        self, actor: Actor, question_id: UUID, draft: QuestionDraft
    ) -> BankQuestion:
        async with self.persistence.transaction() as repository:
            await owned_question(repository, actor, question_id, lock=True)

            return await self._save_question(repository, actor, question_id, draft)

    async def _save_question(
        self, repository: TestsRepository, actor: Actor, question_id: UUID, draft: QuestionDraft
    ) -> BankQuestion:
        draft.spec.require_ready()

        content = draft.spec.content

        assert content is not None

        files = await repository.list_files(actor.account_id, content.file_ids, lock=True)

        if len(files) != len(content.file_ids):
            raise AssignmentError("assignment_file_not_found")

        collections = tuple(sorted(unique_ids(draft.collection_ids, MAX_COLLECTIONS)))

        await lock_collections(repository, actor, collections)

        title = draft.title or Assignment.suggest_title(content, files) or DEFAULT_QUESTION_TITLE
        question = BankQuestion(
            question_id, actor.account_id, title, draft.spec, draft.tags, collections
        )

        await repository.save_question(question)

        return question

    async def get_question(self, actor: Actor, question_id: UUID) -> BankQuestion:
        async with self.persistence.transaction() as repository:
            return await owned_question(repository, actor, question_id)

    async def list_questions(
        self,
        actor: Actor,
        after_id: UUID | None,
        limit: int,
        query: str | None = None,
        tag: str | None = None,
        collection_id: UUID | None = None,
    ) -> list[BankQuestion]:
        require_teacher(actor)
        require_page_size(limit)

        query = clean_text(query, TITLE_MAX_LENGTH) if query is not None else None
        tag = normalize_tag(tag) if tag is not None else None

        async with self.persistence.transaction() as repository:
            if collection_id is not None:
                await owned_collection(repository, actor, collection_id)

            return await repository.list_questions(
                actor.account_id, after_id, limit + 1, query or None, tag, collection_id
            )

    async def copy_question(self, actor: Actor, question_id: UUID) -> BankQuestion:
        async with self.persistence.transaction() as repository:
            source = await owned_question(repository, actor, question_id, lock=True)
            draft = QuestionDraft(source.spec, source.title, source.tags, source.collection_ids)

            return await self._save_question(repository, actor, uuid4(), draft)

    async def delete_question(self, actor: Actor, question_id: UUID) -> None:
        async with self.persistence.transaction() as repository:
            await owned_question(repository, actor, question_id, lock=True)
            await repository.delete_question(actor.account_id, question_id)

    async def create_test(self, actor: Actor, draft: TestDraft) -> InteractiveTest:
        require_teacher(actor)

        async with self.persistence.transaction() as repository:
            return await self._save_test(repository, actor, uuid4(), draft, ())

    async def update_test(self, actor: Actor, test_id: UUID, draft: TestDraft) -> InteractiveTest:
        async with self.persistence.transaction() as repository:
            existing = await owned_test(repository, actor, test_id, lock=True)

            return await self._save_test(repository, actor, test_id, draft, existing.items)

    async def _save_test(
        self,
        repository: TestsRepository,
        actor: Actor,
        test_id: UUID,
        draft: TestDraft,
        existing: tuple[TestItem, ...],
    ) -> InteractiveTest:
        if len(draft.items) > MAX_QUESTIONS:
            raise AssignmentError("invalid_assignment")

        snapshots = {item.id: item for item in existing}
        items: list[TestItem] = []
        bank_ids = sorted(
            {item.question_id for item in draft.items if item.question_id is not None}
        )
        bank = {
            question_id: await owned_question(repository, actor, question_id, lock=True)
            for question_id in bank_ids
        }

        for item in draft.items:
            if item.question_id is not None and item.question is not None:
                raise AssignmentError("invalid_assignment")

            if item.question_id is None and item.question is None and item.item_id is None:
                raise AssignmentError("invalid_assignment")

            if item.item_id is not None and item.item_id not in snapshots:
                raise AssignmentError("assignment_question_not_found")

            item_id = item.item_id or uuid4()

            if item.question_id is not None:
                snapshot = TestItem(item_id, bank[item.question_id].spec)
            elif item.question is not None:
                snapshot = TestItem(item_id, item.question)
            else:
                assert item.item_id is not None

                snapshot = snapshots[item.item_id]

            if item.points is not None:
                snapshot = replace(snapshot, spec=replace(snapshot.spec, points=item.points))

            items.append(snapshot)

        test = InteractiveTest(
            test_id,
            actor.account_id,
            draft.title or DEFAULT_TEST_TITLE,
            tuple(items),
            draft.time_limit_seconds,
            draft.shuffle,
        )

        await require_files(repository, actor.account_id, test.file_ids)

        await repository.save_test(test)

        return test

    async def save_item_to_bank(
        self,
        actor: Actor,
        test_id: UUID,
        item_id: UUID,
        title: str | None,
        tags: tuple[str, ...],
        collection_ids: tuple[UUID, ...],
    ) -> BankQuestion:
        async with self.persistence.transaction() as repository:
            test = await owned_test(repository, actor, test_id, lock=True)
            item = next((item for item in test.items if item.id == item_id), None)

            if item is None:
                raise AssignmentError("assignment_question_not_found")

            draft = QuestionDraft(item.spec, title, tags, collection_ids)

            return await self._save_question(repository, actor, uuid4(), draft)

    async def get_test(self, actor: Actor, test_id: UUID) -> InteractiveTest:
        async with self.persistence.transaction() as repository:
            return await owned_test(repository, actor, test_id)

    async def list_tests(
        self, actor: Actor, after_id: UUID | None, limit: int, query: str | None = None
    ) -> list[InteractiveTest]:
        require_teacher(actor)
        require_page_size(limit)

        query = clean_text(query, TITLE_MAX_LENGTH) if query is not None else None

        async with self.persistence.transaction() as repository:
            return await repository.list_tests(actor.account_id, after_id, limit + 1, query or None)

    async def copy_test(self, actor: Actor, test_id: UUID) -> InteractiveTest:
        async with self.persistence.transaction() as repository:
            test = await owned_test(repository, actor, test_id, lock=True)
            copied = replace(
                test, id=uuid4(), items=tuple(replace(item, id=uuid4()) for item in test.items)
            )

            await require_files(repository, actor.account_id, copied.file_ids)
            await repository.save_test(copied)

            return copied

    async def delete_test(self, actor: Actor, test_id: UUID) -> None:
        async with self.persistence.transaction() as repository:
            await owned_test(repository, actor, test_id, lock=True)
            await repository.delete_test(actor.account_id, test_id)

    async def download_question(self, actor: Actor, question_id: UUID, file_id: UUID) -> Download:
        require_teacher(actor)

        async with self.persistence.transaction() as repository:
            download = await repository.find_question_download(
                actor.account_id, question_id, file_id
            )

        if download is None:
            raise AssignmentError("assignment_file_not_found")

        return download

    async def download_test(self, actor: Actor, test_id: UUID, file_id: UUID) -> Download:
        require_teacher(actor)

        async with self.persistence.transaction() as repository:
            download = await repository.find_test_download(actor.account_id, test_id, file_id)

        if download is None:
            raise AssignmentError("assignment_file_not_found")

        return download
