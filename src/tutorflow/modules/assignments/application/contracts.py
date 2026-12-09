"""Входы и результаты прикладных сценариев личного банка."""

from dataclasses import dataclass, field
from uuid import UUID

from tutorflow.modules.assignments.domain.entities import Assignment, MaterialFile


@dataclass(frozen=True)
class AssignmentDraft:
    title: str | None = None
    description: str | None = None
    text: str = ""
    links: tuple[str, ...] = ()
    file_ids: tuple[UUID, ...] = ()
    tags: tuple[str, ...] = ()
    collection_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class AssignmentOverview:
    assignment: Assignment
    files: tuple[MaterialFile, ...]


@dataclass(frozen=True)
class Download:
    file: MaterialFile
    data: bytes = field(repr=False)
