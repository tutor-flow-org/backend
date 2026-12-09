"""Порты транзакций и хранения материалов преподавателя."""

from contextlib import AbstractAsyncContextManager
from typing import Protocol
from uuid import UUID

from tutorflow.modules.assignments.application.contracts import AssignmentOverview, Download
from tutorflow.modules.assignments.domain.entities import (
    Assignment,
    AssignmentCollection,
    MaterialFile,
)


class AssignmentsRepository(Protocol):
    async def find_assignment(
        self, teacher_id: UUID, assignment_id: UUID, *, lock: bool = False
    ) -> AssignmentOverview | None: ...

    async def list_assignments(
        self,
        teacher_id: UUID,
        after_id: UUID | None,
        limit: int,
        query: str | None,
        tag: str | None,
        collection_id: UUID | None,
    ) -> list[AssignmentOverview]: ...

    async def save_assignment(self, assignment: Assignment) -> None: ...

    async def delete_assignment(self, teacher_id: UUID, assignment_id: UUID) -> None: ...

    async def find_collection(
        self, teacher_id: UUID, collection_id: UUID, *, lock: bool = False
    ) -> AssignmentCollection | None: ...

    async def list_collections(
        self, teacher_id: UUID, after_id: UUID | None, limit: int
    ) -> list[AssignmentCollection]: ...

    async def save_collection(self, collection: AssignmentCollection) -> None: ...

    async def delete_collection(self, teacher_id: UUID, collection_id: UUID) -> None: ...

    async def list_files(
        self, teacher_id: UUID, file_ids: tuple[UUID, ...], *, lock: bool = False
    ) -> tuple[MaterialFile, ...]: ...

    async def save_file(self, file: MaterialFile, data: bytes) -> None: ...

    async def find_download(
        self, teacher_id: UUID, assignment_id: UUID, file_id: UUID
    ) -> Download | None: ...

    async def file_in_use(self, teacher_id: UUID, file_id: UUID) -> bool: ...

    async def delete_file(self, teacher_id: UUID, file_id: UUID) -> None: ...


class AssignmentsUnitOfWork(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[AssignmentsRepository]: ...


class FileValidator(Protocol):
    async def validate(self, filename: str, media_type: str, data: bytes) -> str: ...
