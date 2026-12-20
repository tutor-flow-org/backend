"""Сценарии назначения работ, получатели и снимки материалов."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from random import shuffle
from uuid import UUID, uuid4

from tutorflow.modules.assignments.application.bank import require_page_size, require_teacher
from tutorflow.modules.assignments.application.contracts import Download, FileValidator
from tutorflow.modules.assignments.application.study import (
    PreparationMode,
    SourceMaterial,
    StudyAgent,
    Suggestion,
    validate_pages,
)
from tutorflow.modules.assignments.application.work_contracts import (
    AssignmentSource,
    AttemptProgress,
    InlineMaterialSource,
    LessonRecipient,
    ReviewDraft,
    SavedMaterial,
    TestSource,
    WorkCancelResult,
    WorkChangeResult,
    WorkDetail,
    WorkDraft,
    WorkRepository,
    WorkSource,
    WorkTransaction,
    WorkUnitOfWork,
)
from tutorflow.modules.assignments.domain.attempts import TestAnswer, TestAttempt
from tutorflow.modules.assignments.domain.entities import Assignment, MaterialFile
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.policies import AssignmentPolicy
from tutorflow.modules.assignments.domain.reviews import review_test
from tutorflow.modules.assignments.domain.tests import InteractiveTest, QuestionSpec
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.domain.work import (
    DEFAULT_WORK_TITLE,
    MAX_WORK_ITEMS,
    MAX_WORK_RECIPIENTS,
    MaterialSnapshot,
    Work,
    WorkItem,
)
from tutorflow.modules.identity import Actor, Role
from tutorflow.modules.scheduling import AssignmentLesson
from tutorflow.modules.students import CardReference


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


async def lock_active_cards(
    unit: WorkTransaction, actor: Actor, card_ids: tuple[UUID, ...]
) -> None:
    cards = await unit.cards.find_owned_many(card_ids, actor.account_id, lock=True)

    for card_id in card_ids:
        card = cards.get(card_id)

        if card is None:
            raise AssignmentError("student_card_not_found")

        if card.archived:
            raise AssignmentError("student_card_archived")


async def group_members(
    unit: WorkTransaction, actor: Actor, group_ids: tuple[UUID, ...], *, lock: bool = False
) -> dict[UUID, set[UUID]]:
    groups = await unit.groups.recipient_groups(
        group_ids, actor.account_id, MAX_WORK_RECIPIENTS + 1, lock=lock
    )
    result: dict[UUID, set[UUID]] = {}

    for group_id in group_ids:
        snapshot = groups.get(group_id)

        if snapshot is None:
            raise AssignmentError("group_not_found")

        if snapshot.group.archived:
            raise AssignmentError("group_archived")

        result[group_id] = set(snapshot.card_ids)

    return result


async def resolve_recipients(
    unit: WorkTransaction, actor: Actor, draft: WorkDraft
) -> tuple[tuple[UUID, ...], str | None]:
    if any(
        len(values) > MAX_WORK_RECIPIENTS
        for values in (draft.card_ids, draft.group_ids, draft.exclude_card_ids)
    ):
        raise AssignmentError("invalid_work")

    card_ids = set(draft.card_ids)
    group_ids = tuple(sorted(set(draft.group_ids)))
    groups = await group_members(unit, actor, group_ids)

    for members in groups.values():
        card_ids.update(members)

    lesson = (
        await owned_lesson(unit, actor, draft.lesson_id) if draft.lesson_id is not None else None
    )
    lesson_cards: set[UUID] = {item.card_id for item in lesson.participants} if lesson else set()
    excluded = set(draft.exclude_card_ids)

    if excluded and (not draft.include_lesson_participants or not excluded <= lesson_cards):
        raise AssignmentError("invalid_work")

    if draft.include_lesson_participants:
        card_ids.update(lesson_cards - excluded)

    if not 1 <= len(card_ids) <= MAX_WORK_RECIPIENTS:
        raise AssignmentError("invalid_work")

    targets = tuple(sorted(card_ids))

    await lock_active_cards(unit, actor, targets)

    if await group_members(unit, actor, group_ids, lock=True) != groups:
        raise AssignmentError("work_conflict")

    if lesson is not None:
        locked = await owned_lesson(unit, actor, lesson.id, lock=True)

        if {item.card_id for item in locked.participants} != lesson_cards:
            raise AssignmentError("work_conflict")

        return targets, locked.subject

    return targets, None


async def lesson_recipients(
    unit: WorkTransaction, actor: Actor, lesson_id: UUID
) -> tuple[LessonRecipient, ...]:
    lesson = await owned_lesson(unit, actor, lesson_id)
    cards = await unit.cards.find_owned_many(
        tuple(participant.card_id for participant in lesson.participants),
        actor.account_id,
        lock=False,
    )
    result: list[LessonRecipient] = []

    for participant in lesson.participants:
        card = cards.get(participant.card_id)

        result.append(
            LessonRecipient(
                participant.card_id, participant.name, card is not None and not card.archived
            )
        )

    return tuple(result)


async def owned_history_item(
    repository: WorkRepository, teacher_id: UUID, work_id: UUID, item_id: UUID
) -> WorkItem:
    item = await repository.find_history_item(teacher_id, work_id, item_id)

    if item is None:
        raise AssignmentError("work_item_not_found")

    return item


async def resolve_source(
    repository: WorkRepository,
    teacher_id: UUID,
    source: WorkSource,
    inline_files: dict[UUID, MaterialFile],
) -> MaterialSnapshot | InteractiveTest:
    if isinstance(source, AssignmentSource):
        overview = await repository.find_assignment(teacher_id, source.assignment_id)

        if overview is None:
            raise AssignmentError("assignment_not_found")

        assignment = overview.assignment

        return MaterialSnapshot(assignment.title, assignment.description, assignment.content)

    if isinstance(source, TestSource):
        test = await repository.find_test(teacher_id, source.test_id)

        if test is None:
            raise AssignmentError("assignment_test_not_found")

        test.require_version(source.content_version)
        test.require_ready()

        return test

    if isinstance(source, InlineMaterialSource):
        draft = source.material
        content = MaterialContent(draft.text, draft.links, draft.file_ids)
        files = tuple(
            inline_files[file_id] for file_id in content.file_ids if file_id in inline_files
        )

        if len(files) != len(content.file_ids):
            raise AssignmentError("assignment_file_not_found")

        return MaterialSnapshot(
            draft.title or Assignment.suggest_title(content, files), draft.description, content
        )

    return (
        await owned_history_item(repository, teacher_id, source.work_id, source.item_id)
    ).snapshot


async def resolve_sources(
    repository: WorkRepository, teacher_id: UUID, sources: tuple[WorkSource, ...]
) -> tuple[MaterialSnapshot | InteractiveTest, ...]:
    file_ids = tuple(
        sorted(
            {
                file_id
                for source in sources
                if isinstance(source, InlineMaterialSource)
                for file_id in source.material.file_ids
            }
        )
    )
    inline_files = {file.id: file for file in await repository.list_files(teacher_id, file_ids)}

    return tuple(
        [await resolve_source(repository, teacher_id, source, inline_files) for source in sources]
    )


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


async def student_card(unit: WorkTransaction, actor: Actor, card_id: UUID) -> CardReference:
    if actor.role is not Role.STUDENT:
        raise AssignmentError("student_required")

    card = await unit.cards.find_accessible(card_id, actor, include_archived=True)

    if card is None:
        raise AssignmentError("student_card_not_found")

    return card


async def get_work(
    unit: WorkTransaction, teacher_id: UUID, work_id: UUID, card_id: UUID | None = None
) -> Work:
    work = await unit.works.find_work(teacher_id, work_id)

    if work is None or card_id is not None and work.card_id != card_id:
        raise AssignmentError("work_not_found")

    return work


async def lock_batch(
    unit: WorkTransaction, actor: Actor, batch_id: UUID, selected: tuple[UUID, ...] | None
) -> list[Work]:
    require_teacher(actor)

    available = await unit.works.batch_cards(actor.account_id, batch_id)
    targets = available if selected is None else tuple(sorted(set(selected)))

    if not available or not set(targets) <= set(available):
        raise AssignmentError("work_not_found")

    if not 1 <= len(targets) <= MAX_WORK_RECIPIENTS:
        raise AssignmentError("invalid_work")

    await lock_active_cards(unit, actor, targets)

    rows = await unit.works.lock_batch(actor.account_id, batch_id, targets)

    if len(rows) != len(targets):
        raise AssignmentError("work_conflict")

    return rows


class WorkService:
    def __init__(
        self,
        persistence: WorkUnitOfWork,
        clock: Callable[[], datetime],
        validator: FileValidator | None = None,
        policy: AssignmentPolicy | None = None,
        agent: StudyAgent | None = None,
    ) -> None:
        self.validator = validator
        self.policy = policy or AssignmentPolicy()
        self.agent = agent
        self.persistence = persistence
        self.clock = clock

    async def create(self, actor: Actor, draft: WorkDraft) -> list[Work]:
        require_teacher(actor)

        if not 1 <= len(draft.items) <= MAX_WORK_ITEMS:
            raise AssignmentError("invalid_work")

        async with self.persistence.transaction() as unit:
            cards, lesson_subject = await resolve_recipients(unit, actor, draft)
            snapshots = await resolve_sources(unit.works, actor.account_id, draft.items)

            await lock_snapshot_files(unit.works, actor.account_id, snapshots)

            items = tuple(
                WorkItem(uuid4(), snapshot, paper=isinstance(source, TestSource) and source.paper)
                for snapshot, source in zip(snapshots, draft.items, strict=True)
            )
            now = self.clock()
            batch_id = uuid4()
            works = [
                Work(
                    uuid4(),
                    batch_id,
                    actor.account_id,
                    card_id,
                    draft.lesson_id,
                    draft.title or DEFAULT_WORK_TITLE,
                    now,
                    draft.opens_at or now,
                    draft.due_at,
                    draft.allow_late,
                    items,
                    subject=draft.subject or lesson_subject,
                    library_only=draft.library_only,
                )
                for card_id in cards
            ]

            for source, snapshot in zip(draft.items, snapshots, strict=True):
                if source.save_to_bank:
                    await save_snapshot(unit.works, actor.account_id, snapshot)

            await unit.works.add_works(works)

            return works

    async def lesson_recipients(self, actor: Actor, lesson_id: UUID) -> tuple[LessonRecipient, ...]:
        require_teacher(actor)

        async with self.persistence.transaction() as unit:
            return await lesson_recipients(unit, actor, lesson_id)

    async def list_teacher(
        self,
        actor: Actor,
        after_id: UUID | None,
        limit: int,
        card_id: UUID | None,
        lesson_id: UUID | None,
        batch_id: UUID | None,
    ) -> list[Work]:
        require_teacher(actor)
        require_page_size(limit)

        async with self.persistence.transaction() as unit:
            if card_id is not None:
                await owned_card(unit, actor, card_id)

            return await unit.works.list_works(
                actor.account_id, after_id, limit + 1, card_id, lesson_id, batch_id
            )

    async def list_student(
        self, actor: Actor, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[WorkDetail]:
        require_page_size(limit)

        async with self.persistence.transaction() as unit:
            card = await student_card(unit, actor, card_id)
            rows = await unit.works.list_works(
                card.teacher_id, after_id, limit + 1, card_id, None, None
            )
            now = self.clock()

            visible = [
                work
                for work in rows
                if work.is_open(now)
                and work.cancelled_at is None
                and any(isinstance(i.snapshot, MaterialSnapshot) for i in work.items)
            ]
            marks = await unit.works.material_marks(actor.account_id, [w.id for w in visible])
            file_ids = tuple(
                dict.fromkeys(
                    i.file_ids[0]
                    for w in visible
                    for i in w.items
                    if isinstance(i.snapshot, MaterialSnapshot) and i.file_ids
                )
            )
            files = {f.id: f for f in await unit.works.list_files(card.teacher_id, file_ids)}

            return [
                WorkDetail(
                    work,
                    card.archived,
                    work.is_open(now),
                    now,
                    actor.account_id,
                    tuple(
                        files[i.file_ids[0]]
                        for i in work.items
                        if isinstance(i.snapshot, MaterialSnapshot)
                        and i.file_ids
                        and i.file_ids[0] in files
                    )
                    if work.is_open(now)
                    else (),
                    marks.get(work.id, {}),
                )
                for work in rows
            ]

    async def mark_material(
        self,
        actor: Actor,
        card_id: UUID,
        work_id: UUID,
        item_id: UUID,
        opened: bool,
        favorite: bool | None,
    ) -> None:
        if not opened and favorite is None:
            raise AssignmentError("invalid_work")

        async with self.persistence.transaction() as unit:
            card = await student_card(unit, actor, card_id)
            work = await unit.works.find_work(card.teacher_id, work_id, lock=True)

            if work is None or work.card_id != card_id:
                raise AssignmentError("work_not_found")

            if not work.is_open(self.clock()) or work.cancelled_at is not None:
                raise AssignmentError("work_not_open")

            if not isinstance(work.get_item(item_id).snapshot, MaterialSnapshot):
                raise AssignmentError("work_item_not_found")

            await unit.works.mark_material(actor.account_id, work_id, item_id, opened, favorite)

    async def review_queue(
        self, actor: Actor, after_id: UUID | None, limit: int, pending: bool
    ) -> list[Work]:
        require_teacher(actor)
        require_page_size(limit)

        async with self.persistence.transaction() as unit:
            return await unit.works.list_for_review(
                actor.account_id, after_id, limit + 1, self.clock(), pending
            )

    async def adult_results(
        self, actor: Actor, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[Work]:
        require_page_size(limit)

        if actor.role is not Role.ADULT:
            raise AssignmentError("adult_required")

        async with self.persistence.transaction() as unit:
            card = await unit.cards.find_accessible(card_id, actor, include_archived=True)

            if card is None:
                raise AssignmentError("student_card_not_found")

            return await unit.works.list_published_results(
                card.teacher_id, card_id, after_id, limit + 1
            )

    async def save_review(
        self, actor: Actor, work_id: UUID, item_id: UUID, draft: ReviewDraft
    ) -> WorkItem:
        require_teacher(actor)

        async with self.persistence.transaction() as unit:
            work = await unit.works.find_work(actor.account_id, work_id, lock=True)

            if work is None:
                raise AssignmentError("work_not_found")

            item = work.get_item(item_id)
            now = self.clock()
            attempt = item.attempt

            if not isinstance(item.snapshot, InteractiveTest):
                raise AssignmentError("work_item_not_found")

            if attempt is None or attempt.submission_time(now, work.cancelled_at) is None:
                raise AssignmentError("work_not_submitted")

            review = review_test(
                item.snapshot,
                attempt,
                item.review,
                draft.revision,
                draft.manual_points,
                draft.comment,
                now if draft.publish else None,
                draft.comments,
                draft.topics,
                item.paper,
            )
            updated = replace(item, review=review)

            await unit.works.save_test_review(work, updated)

            return updated

    async def teacher_detail(self, actor: Actor, work_id: UUID) -> WorkDetail:
        require_teacher(actor)

        async with self.persistence.transaction() as unit:
            work = await get_work(unit, actor.account_id, work_id)
            card = await owned_card(unit, actor, work.card_id)

            return await self._detail(unit, work, card.archived, True)

    async def student_detail(self, actor: Actor, card_id: UUID, work_id: UUID) -> WorkDetail:
        async with self.persistence.transaction() as unit:
            card = await student_card(unit, actor, card_id)
            work = await get_work(unit, card.teacher_id, work_id, card_id)

            return await self._detail(
                unit, work, card.archived, work.is_open(self.clock()), actor.account_id
            )

    async def _detail(
        self,
        unit: WorkTransaction,
        work: Work,
        archived: bool,
        visible: bool,
        student_id: UUID | None = None,
    ) -> WorkDetail:
        file_ids = (
            tuple(dict.fromkeys(file_id for item in work.items for file_id in item.file_ids))
            if visible
            else ()
        )
        files = await unit.works.list_files(work.teacher_id, file_ids)

        marks = (
            await unit.works.material_marks(student_id, [work.id])
            if visible
            and student_id
            and any(isinstance(i.snapshot, MaterialSnapshot) for i in work.items)
            else {}
        )

        return WorkDetail(
            work, archived, visible, self.clock(), student_id, files, marks.get(work.id, {})
        )

    async def _lock_student_test(
        self, unit: WorkTransaction, actor: Actor, card_id: UUID, work_id: UUID, item_id: UUID
    ) -> tuple[Work, WorkItem, InteractiveTest, bool]:
        card = await student_card(unit, actor, card_id)

        await unit.cards.find_owned(card_id, card.teacher_id, lock=True)

        card = await student_card(unit, actor, card_id)
        work = await unit.works.find_work(card.teacher_id, work_id, lock=True)

        if work is None or work.card_id != card_id:
            raise AssignmentError("work_not_found")

        item = work.get_item(item_id)

        if not isinstance(item.snapshot, InteractiveTest):
            raise AssignmentError("work_item_not_found")

        if item.attempt is not None and item.attempt.student_id != actor.account_id:
            raise AssignmentError("work_conflict")

        return work, item, item.snapshot, card.archived

    @staticmethod
    def _require_attempt_open(work: Work, archived: bool, now: datetime) -> None:
        work.require_editable()

        if archived:
            raise AssignmentError("student_card_archived")

        if not work.is_open(now) or (
            not work.allow_late and work.due_at is not None and now >= work.due_at
        ):
            raise AssignmentError("work_not_open")

    async def prepare(
        self, actor: Actor, mode: PreparationMode, ids: list[UUID], original: QuestionSpec | None
    ) -> list[QuestionSpec]:
        require_teacher(actor)

        if self.agent is None:
            raise AssignmentError("study_agent_unavailable")

        sources: list[SourceMaterial] = []

        async with self.persistence.transaction() as unit:
            for source_id in dict.fromkeys(ids):
                material = await resolve_source(
                    unit.works, actor.account_id, AssignmentSource(source_id), {}
                )

                assert isinstance(material, MaterialSnapshot)

                files: list[Download] = []

                for file_id in material.file_ids:
                    file = await unit.works.find_download(actor.account_id, source_id, file_id)

                    if file is None:
                        raise AssignmentError("assignment_file_not_found")

                    files.append(file)

                sources.append(SourceMaterial(material, tuple(files)))

        return await self.agent.prepare(mode, sources, original)

    async def pages(self, actor: Actor, work_id: UUID, item_id: UUID) -> list[str]:
        require_teacher(actor)

        async with self.persistence.transaction() as unit:
            work = await get_work(unit, actor.account_id, work_id)
            item = work.get_item(item_id)

            if not item.paper or not item.attempt or not item.attempt.submitted_at:
                raise AssignmentError("work_not_submitted")

            return await unit.works.pages(work, item)

    async def suggest(self, actor: Actor, work_id: UUID, item_id: UUID) -> list[Suggestion]:
        detail = await self.teacher_detail(actor, work_id)
        item = detail.work.get_item(item_id)

        if (
            not isinstance(item.snapshot, InteractiveTest)
            or not item.attempt
            or not item.attempt.submission_time(detail.observed_at, detail.work.cancelled_at)
        ):
            raise AssignmentError("work_not_submitted")

        if self.agent is None:
            raise AssignmentError("study_agent_unavailable")

        pages = await self.pages(actor, work_id, item_id) if item.paper else []

        return await self.agent.review(item.snapshot, item.attempt, pages)

    async def submit_paper(
        self,
        actor: Actor,
        card_id: UUID,
        work_id: UUID,
        item_id: UUID,
        pages: tuple[str, ...],
        paper_version: str,
    ) -> AttemptProgress:
        if actor.role is not Role.STUDENT or self.validator is None:
            raise AssignmentError("student_required")

        await validate_pages(pages, self.validator, self.policy.max_file_bytes)

        async with self.persistence.transaction() as unit:
            work, item, test, archived = await self._lock_student_test(
                unit, actor, card_id, work_id, item_id
            )
            now = self.clock()

            if not item.paper:
                raise AssignmentError("work_conflict")

            test.require_version(paper_version)

            if item.attempt:
                return AttemptProgress(item, item.attempt.submitted_at, now)

            self._require_attempt_open(work, archived, now)

            attempt = TestAttempt(
                actor.account_id, tuple(q.id for q in test.items), None, {}, submitted_at=now
            )
            updated = replace(item, started_at=now, attempt=attempt)

            await unit.works.save_pages(work, updated, pages)
            await unit.works.save_test_attempt(work, updated)

            return AttemptProgress(updated, now, now)

    async def start_test(
        self, actor: Actor, card_id: UUID, work_id: UUID, item_id: UUID
    ) -> AttemptProgress:
        async with self.persistence.transaction() as unit:
            work, item, test, archived = await self._lock_student_test(
                unit, actor, card_id, work_id, item_id
            )
            now = self.clock()
            attempt = item.attempt

            if attempt is not None:
                return AttemptProgress(item, attempt.submission_time(now, work.cancelled_at), now)

            self._require_attempt_open(work, archived, now)

            if item.paper:
                raise AssignmentError("work_conflict")

            order = [question.id for question in test.items]

            if test.shuffle:
                shuffle(order)

            started_at = item.started_at or now
            expiry = (
                started_at + timedelta(seconds=test.time_limit_seconds)
                if test.time_limit_seconds is not None
                else None
            )

            if expiry is not None and not work.allow_late and work.due_at is not None:
                expiry = min(expiry, work.due_at)

            attempt = TestAttempt(actor.account_id, tuple(order), expiry, {})
            updated = replace(item, started_at=started_at, attempt=attempt)

            await unit.works.save_test_attempt(work, updated)

            return AttemptProgress(updated, attempt.submission_time(now, work.cancelled_at), now)

    async def save_test_answer(
        self,
        actor: Actor,
        card_id: UUID,
        work_id: UUID,
        item_id: UUID,
        question_id: UUID,
        value: TestAnswer | None,
        revision: int,
    ) -> AttemptProgress:
        async with self.persistence.transaction() as unit:
            work, item, test, archived = await self._lock_student_test(
                unit, actor, card_id, work_id, item_id
            )
            now = self.clock()
            attempt = item.attempt

            if attempt is None:
                raise AssignmentError("work_conflict")

            submitted_at = attempt.submission_time(now, work.cancelled_at)

            if submitted_at is not None:
                return AttemptProgress(item, submitted_at, now)

            self._require_attempt_open(work, archived, now)

            question = next(
                (question for question in test.items if question.id == question_id), None
            )

            if question is None:
                raise AssignmentError("work_item_not_found")

            updated_attempt = attempt.answer(question, value, revision)
            updated = replace(item, attempt=updated_attempt)

            if updated_attempt != attempt:
                await unit.works.save_test_attempt(work, updated)

            return AttemptProgress(updated, None, now)

    async def submit_test(
        self, actor: Actor, card_id: UUID, work_id: UUID, item_id: UUID, revision: int
    ) -> AttemptProgress:
        async with self.persistence.transaction() as unit:
            work, item, _, archived = await self._lock_student_test(
                unit, actor, card_id, work_id, item_id
            )
            now = self.clock()
            attempt = item.attempt

            if attempt is None:
                raise AssignmentError("work_conflict")

            submitted_at = attempt.submission_time(now, work.cancelled_at)

            if submitted_at is not None:
                return AttemptProgress(item, submitted_at, now)

            self._require_attempt_open(work, archived, now)

            updated = replace(item, attempt=attempt.submit(now, revision))

            await unit.works.save_test_attempt(work, updated)

            return AttemptProgress(updated, now, now)

    async def update_deadline(
        self,
        actor: Actor,
        batch_id: UUID,
        due_at: datetime | None,
        allow_late: bool | None,
        card_ids: tuple[UUID, ...] | None,
    ) -> WorkChangeResult:
        async with self.persistence.transaction() as unit:
            works = await lock_batch(unit, actor, batch_id, card_ids)
            changed: list[UUID] = []
            unchanged: list[UUID] = []

            for work in works:
                if work.cancelled_at is not None:
                    unchanged.append(work.id)
                else:
                    await unit.works.save_work_deadline(work.with_deadline(due_at, allow_late))
                    changed.append(work.id)

            return WorkChangeResult(tuple(changed), tuple(unchanged))

    async def correct(
        self,
        actor: Actor,
        batch_id: UUID,
        item_id: UUID,
        source: WorkSource,
        card_ids: tuple[UUID, ...] | None,
    ) -> WorkChangeResult:
        async with self.persistence.transaction() as unit:
            works = await lock_batch(unit, actor, batch_id, card_ids)
            eligible: list[tuple[Work, WorkItem]] = []
            unchanged: list[UUID] = []

            for work in works:
                item = work.get_item(item_id)

                if work.cancelled_at is not None or item.started_at is not None:
                    unchanged.append(work.id)
                else:
                    eligible.append((work, item))

            if not eligible:
                return WorkChangeResult((), tuple(unchanged))

            (snapshot,) = await resolve_sources(unit.works, actor.account_id, (source,))

            if isinstance(snapshot, InteractiveTest) and any(
                work.library_only for work, _ in eligible
            ):
                raise AssignmentError("invalid_work")

            await lock_snapshot_files(unit.works, actor.account_id, (snapshot,))

            if source.save_to_bank:
                await save_snapshot(unit.works, actor.account_id, snapshot)

            for work, item in eligible:
                await unit.works.save_work_item(work, item.corrected(snapshot))

            return WorkChangeResult(tuple(work.id for work, _ in eligible), tuple(unchanged))

    async def cancel(
        self, actor: Actor, batch_id: UUID, card_ids: tuple[UUID, ...] | None
    ) -> WorkCancelResult:
        async with self.persistence.transaction() as unit:
            works = await lock_batch(unit, actor, batch_id, card_ids)
            deleted: list[UUID] = []
            cancelled: list[UUID] = []
            unchanged: list[UUID] = []
            now = self.clock()

            for work in works:
                if work.cancelled_at is not None:
                    unchanged.append(work.id)
                elif work.started:
                    await unit.works.cancel_work(replace(work, cancelled_at=now))
                    cancelled.append(work.id)
                else:
                    await unit.works.delete_work(work)
                    deleted.append(work.id)

            return WorkCancelResult(tuple(deleted), tuple(cancelled), tuple(unchanged))

    async def save_history_item(self, actor: Actor, work_id: UUID, item_id: UUID) -> SavedMaterial:
        require_teacher(actor)

        async with self.persistence.transaction() as unit:
            snapshot = (
                await owned_history_item(unit.works, actor.account_id, work_id, item_id)
            ).snapshot

            await lock_snapshot_files(unit.works, actor.account_id, (snapshot,))

            return await save_snapshot(unit.works, actor.account_id, snapshot)

    async def download(
        self, actor: Actor, work_id: UUID, item_id: UUID, file_id: UUID, card_id: UUID | None = None
    ) -> Download:
        async with self.persistence.transaction() as unit:
            if card_id is None:
                require_teacher(actor)

                work = await get_work(unit, actor.account_id, work_id)
            else:
                card = await student_card(unit, actor, card_id)
                work = await get_work(unit, card.teacher_id, work_id, card_id)

                if not work.is_open(self.clock()):
                    raise AssignmentError("work_not_open")

            result = await unit.works.find_work_download(work.teacher_id, work.id, item_id, file_id)

            if result is None:
                raise AssignmentError("assignment_file_not_found")

            return result
