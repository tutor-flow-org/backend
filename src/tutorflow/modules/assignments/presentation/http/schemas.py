"""HTTP-входы и проекции личного банка заданий."""

from typing import Annotated, Self
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tutorflow.modules.assignments.application.contracts import AssignmentDraft, AssignmentOverview
from tutorflow.modules.assignments.domain.entities import AssignmentCollection, MaterialFile
from tutorflow.modules.assignments.domain.values import (
    DESCRIPTION_MAX_LENGTH,
    LINK_MAX_LENGTH,
    MAX_COLLECTIONS,
    MAX_FILES,
    MAX_LINKS,
    MAX_PAGE_SIZE,
    MAX_TAGS,
    TAG_MAX_LENGTH,
    TEXT_MAX_LENGTH,
    TITLE_MAX_LENGTH,
)


PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Title = Annotated[str, Field(max_length=TITLE_MAX_LENGTH)]
Description = Annotated[str, Field(max_length=DESCRIPTION_MAX_LENGTH)]
Text = Annotated[str, Field(max_length=TEXT_MAX_LENGTH)]
Links = Annotated[
    tuple[Annotated[str, Field(max_length=LINK_MAX_LENGTH)], ...], Field(max_length=MAX_LINKS)
]
Files = Annotated[tuple[UUID, ...], Field(max_length=MAX_FILES)]
Tags = Annotated[
    tuple[Annotated[str, Field(max_length=TAG_MAX_LENGTH)], ...], Field(max_length=MAX_TAGS)
]
Collections = Annotated[tuple[UUID, ...], Field(max_length=MAX_COLLECTIONS)]


class AssignmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title | None = None
    description: Description | None = None
    text: Text = ""
    links: Links = ()
    file_ids: Files = ()
    tags: Tags = ()
    collection_ids: Collections = ()

    def to_draft(self) -> AssignmentDraft:
        return AssignmentDraft(
            self.title,
            self.description,
            self.text,
            self.links,
            self.file_ids,
            self.tags,
            self.collection_ids,
        )


class AssignmentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title | None = None
    description: Description | None = None
    text: Text | None = None
    links: Links | None = None
    file_ids: Files | None = None
    tags: Tags | None = None
    collection_ids: Collections | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set - {"title", "description"}
        ):
            raise ValueError("Укажите изменяемые поля")

        return self


class CollectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title


class CollectionView(BaseModel):
    id: UUID
    title: str

    @classmethod
    def from_collection(cls, collection: AssignmentCollection) -> Self:
        return cls(id=collection.id, title=collection.title)


class FileView(BaseModel):
    id: UUID
    filename: str
    media_type: str
    size: int

    @classmethod
    def from_file(cls, file: MaterialFile) -> Self:
        return cls(id=file.id, filename=file.filename, media_type=file.media_type, size=file.size)


class AssignmentView(BaseModel):
    id: UUID
    title: str
    description: str | None
    text: str
    links: tuple[str, ...]
    files: tuple[FileView, ...]
    tags: tuple[str, ...]
    collection_ids: tuple[UUID, ...]

    @classmethod
    def from_overview(cls, overview: AssignmentOverview) -> Self:
        assignment = overview.assignment

        return cls(
            id=assignment.id,
            title=assignment.title,
            description=assignment.description,
            text=assignment.content.text,
            links=assignment.content.links,
            files=tuple(FileView.from_file(file) for file in overview.files),
            tags=assignment.tags,
            collection_ids=assignment.collection_ids,
        )


class Page[T](BaseModel):
    items: list[T]
    next_after: UUID | None
