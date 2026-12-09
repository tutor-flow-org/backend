"""Сущности личного банка и неизменяемые метаданные файлов."""

from dataclasses import dataclass
from uuid import UUID

from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.values import (
    DESCRIPTION_MAX_LENGTH,
    FILENAME_MAX_LENGTH,
    MAX_COLLECTIONS,
    TITLE_MAX_LENGTH,
    MaterialContent,
    clean_text,
    normalize_tags,
    unique_ids,
)


@dataclass(frozen=True)
class MaterialFile:
    id: UUID
    teacher_id: UUID
    filename: str
    media_type: str
    size: int

    def __post_init__(self) -> None:
        if (
            not self.filename.strip()
            or self.filename != self.filename.strip()
            or len(self.filename) > FILENAME_MAX_LENGTH
            or any(not char.isprintable() or char in "/\\" for char in self.filename)
            or self.filename in {".", ".."}
            or self.size <= 0
        ):
            raise AssignmentError("invalid_assignment_file")


@dataclass(frozen=True)
class Assignment:
    id: UUID
    teacher_id: UUID
    title: str
    description: str | None
    content: MaterialContent
    tags: tuple[str, ...] = ()
    collection_ids: tuple[UUID, ...] = ()

    def __post_init__(self) -> None:
        title = clean_text(self.title, TITLE_MAX_LENGTH, required=True)
        description = (
            clean_text(self.description, DESCRIPTION_MAX_LENGTH)
            if self.description is not None
            else None
        )

        object.__setattr__(self, "title", title)
        object.__setattr__(self, "description", description or None)
        object.__setattr__(self, "tags", normalize_tags(self.tags))
        object.__setattr__(self, "collection_ids", unique_ids(self.collection_ids, MAX_COLLECTIONS))

    @staticmethod
    def suggest_title(content: MaterialContent, files: tuple[MaterialFile, ...]) -> str:
        if content.text:
            return " ".join(content.text.split())[:TITLE_MAX_LENGTH].strip()

        if files:
            return files[0].filename[:TITLE_MAX_LENGTH].strip()

        return content.links[0][:TITLE_MAX_LENGTH].strip()


@dataclass(frozen=True)
class AssignmentCollection:
    id: UUID
    teacher_id: UUID
    title: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", clean_text(self.title, TITLE_MAX_LENGTH, required=True))
