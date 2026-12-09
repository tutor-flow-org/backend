"""Фиксация снимков материалов и явное сохранение копий в личный банк."""

from dataclasses import replace
from uuid import UUID, uuid4

from tutorflow.modules.assignments.application.work_contracts import SavedMaterial, WorkSource
from tutorflow.modules.assignments.application.work_ports import WorkRepository
from tutorflow.modules.assignments.domain.entities import Assignment
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.tests import InteractiveTest
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.domain.work import MaterialSnapshot, WorkItem


async def owned_history_item(
    repository: WorkRepository, teacher_id: UUID, work_id: UUID, item_id: UUID
) -> WorkItem:
    item = await repository.find_history_item(teacher_id, work_id, item_id)

    if item is None:
        raise AssignmentError("work_item_not_found")

    return item


async def resolve_source(
    repository: WorkRepository, teacher_id: UUID, source: WorkSource
) -> MaterialSnapshot | InteractiveTest:
    if source.assignment_id is not None:
        overview = await repository.find_assignment(teacher_id, source.assignment_id)

        if overview is None:
            raise AssignmentError("assignment_not_found")

        assignment = overview.assignment

        return MaterialSnapshot(assignment.title, assignment.description, assignment.content)

    if source.test_id is not None:
        test = await repository.find_test(teacher_id, source.test_id)

        if test is None:
            raise AssignmentError("assignment_test_not_found")

        test.require_ready()

        return test

    if source.material is not None:
        draft = source.material
        content = MaterialContent(draft.text, draft.links, draft.file_ids)
        files = await repository.list_files(teacher_id, content.file_ids)

        if len(files) != len(content.file_ids):
            raise AssignmentError("assignment_file_not_found")

        return MaterialSnapshot(
            draft.title or Assignment.suggest_title(content, files), draft.description, content
        )

    assert source.history_work_id is not None and source.history_item_id is not None

    return (
        await owned_history_item(
            repository, teacher_id, source.history_work_id, source.history_item_id
        )
    ).snapshot


async def lock_snapshot_files(
    repository: WorkRepository,
    teacher_id: UUID,
    snapshots: tuple[MaterialSnapshot | InteractiveTest, ...],
) -> None:
    file_ids = tuple(sorted({file_id for snapshot in snapshots for file_id in snapshot.file_ids}))

    if len(await repository.list_files(teacher_id, file_ids, lock=True)) != len(file_ids):
        raise AssignmentError("assignment_file_not_found")


async def save_snapshot(
    repository: WorkRepository, teacher_id: UUID, snapshot: MaterialSnapshot | InteractiveTest
) -> SavedMaterial:
    if isinstance(snapshot, InteractiveTest):
        test = replace(
            snapshot, id=uuid4(), items=tuple(replace(item, id=uuid4()) for item in snapshot.items)
        )

        await repository.save_test(test)

        return SavedMaterial("test", test.id)

    assignment = Assignment(
        uuid4(), teacher_id, snapshot.title, snapshot.description, snapshot.content
    )

    await repository.save_assignment(assignment)

    return SavedMaterial("assignment", assignment.id)
