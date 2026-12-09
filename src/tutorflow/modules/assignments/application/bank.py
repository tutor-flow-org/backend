"""Сценарии личного банка, коллекций и авторизованной выдачи файлов."""

from dataclasses import replace
from uuid import UUID, uuid4

from tutorflow.modules.assignments.application.contracts import (
    AssignmentDraft,
    AssignmentOverview,
    AssignmentsRepository,
    AssignmentsUnitOfWork,
    Download,
    FileValidator,
)
from tutorflow.modules.assignments.domain.entities import (
    Assignment,
    AssignmentCollection,
    MaterialFile,
)
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.policies import AssignmentPolicy
from tutorflow.modules.assignments.domain.values import (
    MAX_COLLECTIONS,
    MAX_PAGE_SIZE,
    TITLE_MAX_LENGTH,
    MaterialContent,
    clean_text,
    normalize_tag,
    unique_ids,
)
from tutorflow.modules.identity import Actor, Role


def require_teacher(actor: Actor) -> None:
    if actor.role is not Role.TEACHER:
        raise AssignmentError("teacher_required")


def require_page_size(limit: int) -> None:
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise AssignmentError("invalid_assignment")


async def owned_assignment(
    repository: AssignmentsRepository, actor: Actor, assignment_id: UUID, *, lock: bool = False
) -> AssignmentOverview:
    require_teacher(actor)

    result = await repository.find_assignment(actor.account_id, assignment_id, lock=lock)

    if result is None:
        raise AssignmentError("assignment_not_found")

    return result


async def owned_collection(
    repository: AssignmentsRepository, actor: Actor, collection_id: UUID, *, lock: bool = False
) -> AssignmentCollection:
    require_teacher(actor)

    result = await repository.find_collection(actor.account_id, collection_id, lock=lock)

    if result is None:
        raise AssignmentError("assignment_collection_not_found")

    return result


async def lock_collections(
    repository: AssignmentsRepository, actor: Actor, collection_ids: tuple[UUID, ...]
) -> None:
    if len(await repository.find_collections(actor.account_id, collection_ids, lock=True)) != len(
        collection_ids
    ):
        raise AssignmentError("assignment_collection_not_found")


class AssignmentService:
    def __init__(
        self, persistence: AssignmentsUnitOfWork, policy: AssignmentPolicy, validator: FileValidator
    ) -> None:
        self.persistence = persistence
        self.policy = policy
        self.validator = validator

    async def create(self, actor: Actor, draft: AssignmentDraft) -> AssignmentOverview:
        require_teacher(actor)

        async with self.persistence.transaction() as repository:
            return await self._save(repository, actor, uuid4(), draft)

    async def get(self, actor: Actor, assignment_id: UUID) -> AssignmentOverview:
        async with self.persistence.transaction() as repository:
            return await owned_assignment(repository, actor, assignment_id)

    async def list_assignments(
        self,
        actor: Actor,
        after_id: UUID | None,
        limit: int,
        query: str | None = None,
        tag: str | None = None,
        collection_id: UUID | None = None,
    ) -> list[AssignmentOverview]:
        require_teacher(actor)
        require_page_size(limit)

        query = clean_text(query, TITLE_MAX_LENGTH) if query is not None else None
        tag = normalize_tag(tag) if tag is not None else None

        async with self.persistence.transaction() as repository:
            if collection_id is not None:
                await owned_collection(repository, actor, collection_id)

            return await repository.list_assignments(
                actor.account_id, after_id, limit + 1, query or None, tag, collection_id
            )

    async def update(
        self, actor: Actor, assignment_id: UUID, changes: dict[str, object]
    ) -> AssignmentOverview:
        async with self.persistence.transaction() as repository:
            current = (
                await owned_assignment(repository, actor, assignment_id, lock=True)
            ).assignment
            draft = AssignmentDraft(
                current.title,
                current.description,
                current.content.text,
                current.content.links,
                current.content.file_ids,
                current.tags,
                current.collection_ids,
            )

            if not changes or changes.keys() - {
                "title",
                "description",
                "text",
                "links",
                "file_ids",
                "tags",
                "collection_ids",
            }:
                raise AssignmentError("invalid_assignment")

            draft = replace(draft, **changes)

            return await self._save(repository, actor, assignment_id, draft)

    async def _save(
        self,
        repository: AssignmentsRepository,
        actor: Actor,
        assignment_id: UUID,
        draft: AssignmentDraft,
    ) -> AssignmentOverview:
        content = MaterialContent(draft.text, tuple(draft.links), tuple(draft.file_ids))
        collection_ids = unique_ids(tuple(draft.collection_ids), MAX_COLLECTIONS)
        files = await repository.list_files(actor.account_id, content.file_ids, lock=True)

        if len(files) != len(content.file_ids):
            raise AssignmentError("assignment_file_not_found")

        await lock_collections(repository, actor, collection_ids)

        title = draft.title or Assignment.suggest_title(content, files)
        assignment = Assignment(
            assignment_id,
            actor.account_id,
            title,
            draft.description,
            content,
            tuple(draft.tags),
            tuple(sorted(collection_ids)),
        )

        await repository.save_assignment(assignment)

        return AssignmentOverview(assignment, files)

    async def delete(self, actor: Actor, assignment_id: UUID) -> None:
        async with self.persistence.transaction() as repository:
            await owned_assignment(repository, actor, assignment_id, lock=True)
            await repository.delete_assignment(actor.account_id, assignment_id)

    async def create_collection(self, actor: Actor, title: str) -> AssignmentCollection:
        require_teacher(actor)

        collection = AssignmentCollection(uuid4(), actor.account_id, title)

        async with self.persistence.transaction() as repository:
            await repository.save_collection(collection)

        return collection

    async def list_collections(
        self, actor: Actor, after_id: UUID | None, limit: int
    ) -> list[AssignmentCollection]:
        require_teacher(actor)
        require_page_size(limit)

        async with self.persistence.transaction() as repository:
            return await repository.list_collections(actor.account_id, after_id, limit + 1)

    async def get_collection(self, actor: Actor, collection_id: UUID) -> AssignmentCollection:
        async with self.persistence.transaction() as repository:
            return await owned_collection(repository, actor, collection_id)

    async def update_collection(
        self, actor: Actor, collection_id: UUID, title: str
    ) -> AssignmentCollection:
        async with self.persistence.transaction() as repository:
            collection = replace(
                await owned_collection(repository, actor, collection_id, lock=True), title=title
            )

            await repository.save_collection(collection)

        return collection

    async def delete_collection(self, actor: Actor, collection_id: UUID) -> None:
        async with self.persistence.transaction() as repository:
            await owned_collection(repository, actor, collection_id, lock=True)
            await repository.delete_collection(actor.account_id, collection_id)

    async def upload(
        self, actor: Actor, filename: str, media_type: str, data: bytes
    ) -> MaterialFile:
        require_teacher(actor)

        if not 1 <= len(data) <= self.policy.max_file_bytes:
            raise AssignmentError("invalid_assignment_file")

        file = MaterialFile(uuid4(), actor.account_id, filename, media_type, len(data))
        detected = await self.validator.validate(filename, media_type, data)
        file = replace(file, media_type=detected)

        async with self.persistence.transaction() as repository:
            await repository.save_file(file, data)

        return file

    async def download(self, actor: Actor, assignment_id: UUID, file_id: UUID) -> Download:
        require_teacher(actor)

        async with self.persistence.transaction() as repository:
            download = await repository.find_download(actor.account_id, assignment_id, file_id)

        if download is None:
            raise AssignmentError("assignment_file_not_found")

        return download

    async def delete_file(self, actor: Actor, file_id: UUID) -> None:
        require_teacher(actor)

        async with self.persistence.transaction() as repository:
            if not await repository.list_files(actor.account_id, (file_id,), lock=True):
                raise AssignmentError("assignment_file_not_found")

            if await repository.file_in_use(actor.account_id, file_id):
                raise AssignmentError("assignment_file_in_use")

            await repository.delete_file(actor.account_id, file_id)
