"""Выбор и фиксация собственных активных получателей назначения."""

from uuid import UUID

from tutorflow.modules.assignments.application.work_contracts import LessonRecipient, WorkDraft
from tutorflow.modules.assignments.application.work_ports import WorkTransaction
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.work import MAX_WORK_RECIPIENTS
from tutorflow.modules.identity.public import Actor
from tutorflow.modules.scheduling.public import AssignmentLesson
from tutorflow.modules.students.public import CardReference


async def owned_card(
    unit: WorkTransaction, actor: Actor, card_id: UUID, *, lock: bool = False, active: bool = False
) -> CardReference:
    card = await unit.cards.find_owned(card_id, actor.account_id, lock=lock)

    if card is None:
        raise AssignmentError("student_card_not_found")

    if active and card.archived:
        raise AssignmentError("student_card_archived")

    return card


async def owned_lesson(
    unit: WorkTransaction, actor: Actor, lesson_id: UUID, *, lock: bool = False
) -> AssignmentLesson:
    lesson = await unit.lessons.find_assignment_lesson(actor.account_id, lesson_id, lock=lock)

    if lesson is None:
        raise AssignmentError("lesson_not_found")

    return lesson


async def group_members(
    unit: WorkTransaction, actor: Actor, group_id: UUID, *, lock: bool = False
) -> set[UUID]:
    group = await unit.groups.find(group_id, actor.account_id, lock=lock)

    if group is None:
        raise AssignmentError("group_not_found")

    if group.archived:
        raise AssignmentError("group_archived")

    members = await unit.groups.members(group.id, MAX_WORK_RECIPIENTS + 1)

    return {member.card_id for member in members}


async def resolve_recipients(
    unit: WorkTransaction, actor: Actor, draft: WorkDraft
) -> tuple[UUID, ...]:
    if any(
        len(values) > MAX_WORK_RECIPIENTS
        for values in (draft.card_ids, draft.group_ids, draft.exclude_card_ids)
    ):
        raise AssignmentError("invalid_work")

    card_ids = set(draft.card_ids)
    groups = {
        group_id: await group_members(unit, actor, group_id)
        for group_id in sorted(set(draft.group_ids))
    }

    for members in groups.values():
        card_ids.update(members)

    lesson = (
        await owned_lesson(unit, actor, draft.lesson_id) if draft.lesson_id is not None else None
    )
    lesson_cards = {item.card_id for item in lesson.participants} if lesson else set()
    excluded = set(draft.exclude_card_ids)

    if excluded and (not draft.include_lesson_participants or not excluded <= lesson_cards):
        raise AssignmentError("invalid_work")

    if draft.include_lesson_participants:
        card_ids.update(lesson_cards - excluded)

    if not 1 <= len(card_ids) <= MAX_WORK_RECIPIENTS:
        raise AssignmentError("invalid_work")

    for card_id in sorted(card_ids):
        await owned_card(unit, actor, card_id, lock=True, active=True)

    for group_id, members in groups.items():
        if await group_members(unit, actor, group_id, lock=True) != members:
            raise AssignmentError("work_conflict")

    if lesson is not None:
        locked = await owned_lesson(unit, actor, lesson.id, lock=True)

        if {item.card_id for item in locked.participants} != lesson_cards:
            raise AssignmentError("work_conflict")

    return tuple(sorted(card_ids))


async def lesson_recipients(
    unit: WorkTransaction, actor: Actor, lesson_id: UUID
) -> tuple[LessonRecipient, ...]:
    lesson = await owned_lesson(unit, actor, lesson_id)
    result = []

    for participant in lesson.participants:
        card = await unit.cards.find_owned(participant.card_id, actor.account_id, lock=False)

        result.append(
            LessonRecipient(
                participant.card_id, participant.name, card is not None and not card.archived
            )
        )

    return tuple(result)
