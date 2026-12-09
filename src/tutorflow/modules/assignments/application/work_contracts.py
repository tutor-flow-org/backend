"""Команды назначения и результаты массовых изменений индивидуальной работы."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from tutorflow.modules.assignments.application.contracts import AssignmentDraft
from tutorflow.modules.assignments.domain.entities import MaterialFile
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.work import Work


@dataclass(frozen=True)
class WorkSource:
    assignment_id: UUID | None = None
    test_id: UUID | None = None
    material: AssignmentDraft | None = None
    history_work_id: UUID | None = None
    history_item_id: UUID | None = None
    save_to_bank: bool = False

    def __post_init__(self) -> None:
        history = self.history_work_id is not None

        if (
            history != (self.history_item_id is not None)
            or sum(
                (
                    self.assignment_id is not None,
                    self.test_id is not None,
                    self.material is not None,
                    history,
                )
            )
            != 1
            or self.save_to_bank
            and self.material is None
            and not history
        ):
            raise AssignmentError("invalid_work")


@dataclass(frozen=True)
class WorkDraft:
    items: tuple[WorkSource, ...]
    card_ids: tuple[UUID, ...] = ()
    group_ids: tuple[UUID, ...] = ()
    lesson_id: UUID | None = None
    include_lesson_participants: bool = True
    exclude_card_ids: tuple[UUID, ...] = ()
    title: str | None = None
    opens_at: datetime | None = None
    due_at: datetime | None = None
    allow_late: bool = True


@dataclass(frozen=True)
class LessonRecipient:
    card_id: UUID
    name: str
    eligible: bool


@dataclass(frozen=True)
class WorkDetail:
    work: Work
    archived: bool
    content_visible: bool
    files: tuple[MaterialFile, ...] = ()


@dataclass(frozen=True)
class WorkChangeResult:
    changed: tuple[UUID, ...]
    unchanged: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class WorkCancelResult:
    deleted: tuple[UUID, ...]
    cancelled: tuple[UUID, ...]
    unchanged: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class SavedMaterial:
    kind: str
    id: UUID
