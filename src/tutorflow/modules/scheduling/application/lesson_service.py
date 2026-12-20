"""Сценарии занятий и правила доступа к ним."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from tutorflow.modules.identity import Actor, Role
from tutorflow.modules.scheduling.application.lesson_contracts import (
    LessonCalendarPreparation,
    LessonCursor,
    LessonDraft,
    LessonPatch,
    LessonResult,
    LessonRevision,
    LessonSources,
    LessonsUnitOfWork,
    LessonTransaction,
    OwnLesson,
    ParticipantDraft,
    PaymentEntryDraft,
    PaymentMonth,
    PreferencesPatch,
    TeachingPreferences,
)
from tutorflow.modules.scheduling.domain.change_requests import (
    ChangeKind,
    ChangeState,
    LessonChangeRequest,
)
from tutorflow.modules.scheduling.domain.completion import Attendance, LessonOutcome
from tutorflow.modules.scheduling.domain.exceptions import LessonError
from tutorflow.modules.scheduling.domain.lessons import (
    Lesson,
    LessonConditions,
    LessonParticipant,
    ReplyState,
)
from tutorflow.modules.scheduling.domain.policies import LessonPolicy
from tutorflow.modules.scheduling.domain.values import (
    LessonPayment,
    LessonPrice,
    LessonReceivable,
    RevisionKind,
)
from tutorflow.modules.students import CardReference, ConfirmationRecipient


def require_teacher(actor: Actor) -> None:
    if actor.role is not Role.TEACHER:
        raise LessonError("teacher_required")


def require_limit(limit: int, policy: LessonPolicy) -> None:
    if not 1 <= limit <= policy.page_max_size:
        raise LessonError("invalid_lesson_range")


def require_range(
    start: datetime, end: datetime, limit: int, policy: LessonPolicy
) -> tuple[datetime, datetime]:
    require_limit(limit, policy)

    try:
        if start.utcoffset() is None or end.utcoffset() is None:
            raise ValueError

        start, end = start.astimezone(UTC), end.astimezone(UTC)

        if not timedelta(0) < end - start <= timedelta(days=policy.max_range_days):
            raise ValueError
    except (ValueError, OverflowError) as error:
        raise LessonError("invalid_lesson_range") from error

    return start, end


async def owned_lesson(
    unit: LessonTransaction,
    actor: Actor,
    lesson_id: UUID,
    *,
    lock: bool = False,
    include_deleted: bool = False,
) -> Lesson:
    require_teacher(actor)

    lesson = await unit.lessons.find(
        lesson_id, actor.account_id, lock=lock, include_deleted=include_deleted
    )

    if lesson is None:
        raise LessonError("lesson_not_found")

    return lesson


async def with_warnings(
    unit: LessonTransaction, lesson: Lesson, policy: LessonPolicy, now: datetime
) -> LessonResult:
    if lesson.deleted or lesson.cancelled:
        return LessonResult(lesson, now)

    warnings = await unit.lessons.warnings(lesson, policy.conflict_limit + 1)

    return LessonResult(
        lesson, now, tuple(warnings[: policy.conflict_limit]), len(warnings) > policy.conflict_limit
    )


class LessonParticipantBuilder:
    def __init__(self, policy: LessonPolicy) -> None:
        self.policy = policy

    async def sources(
        self,
        unit: LessonTransaction,
        actor: Actor,
        group_id: UUID | None,
        commands: tuple[ParticipantDraft, ...] | None,
        previous: Lesson | None = None,
        extra_card_ids: tuple[UUID, ...] = (),
    ) -> LessonSources:
        group = await unit.groups.find(group_id, actor.account_id, lock=False) if group_id else None
        preserve = previous is not None and commands is None
        implicit_group = previous is None and commands is None and group is not None

        if previous is None and group_id is not None and (group is None):
            raise LessonError("group_not_found")

        if previous is None and group is not None and group.archived:
            raise LessonError("group_archived")

        if preserve and previous is not None:
            commands = tuple(
                ParticipantDraft(item.card_id, item.profile_id, item.price)
                for item in previous.participants
            )
        elif implicit_group and group is not None:
            members = await unit.groups.members(group.id, self.policy.max_participants + 1)
            commands = tuple(ParticipantDraft(item.card_id) for item in members)

        commands = commands or ()

        self.policy.require_count(len(commands))

        if len({command.card_id for command in commands}) != len(commands):
            raise LessonError("lesson_duplicate_participant")

        requested_ids = {command.card_id for command in commands}
        previous_ids: set[UUID] = (
            {item.card_id for item in previous.participants} if previous else set()
        )
        lock_ids = requested_ids | previous_ids | set(extra_card_ids)

        cards: dict[UUID, CardReference] = {}

        for card_id in sorted(lock_ids):
            card = await unit.cards.find_owned(card_id, actor.account_id, lock=True)

            if card is None:
                if card_id in requested_ids and not (preserve and card_id in previous_ids):
                    raise LessonError("student_card_not_found")
            else:
                cards[card_id] = card

        if group_id is not None:
            group = await unit.groups.find(group_id, actor.account_id, lock=True)

            if previous is None and (group is None):
                raise LessonError("group_not_found")

            if previous is None and group is not None and group.archived:
                raise LessonError("group_archived")

            if implicit_group and group is not None:
                current = await unit.groups.members(group.id, self.policy.max_participants + 1)

                if {item.card_id for item in current} != {item.card_id for item in commands}:
                    raise LessonError("group_conflict")

        group_prices = (
            await unit.groups.prices(group.id, tuple(item.card_id for item in commands))
            if group
            else {}
        )

        await unit.lessons.lock_calendar(actor.account_id)

        return LessonSources(
            tuple(sorted(commands, key=lambda item: item.card_id)),
            cards,
            group,
            group_prices,
            preserve,
        )

    async def build(
        self,
        unit: LessonTransaction,
        sources: LessonSources,
        conditions: LessonConditions,
        confirmation: bool,
        default_price: LessonPrice | None,
        now: datetime,
        *,
        previous: Lesson | None = None,
        reset: bool = False,
    ) -> tuple[LessonParticipant, ...]:
        rescheduled = previous is not None and (
            previous.conditions.starts_at != conditions.starts_at
            or previous.conditions.duration_minutes != conditions.duration_minutes
        )
        previous_parts = {item.card_id: item for item in previous.participants} if previous else {}
        result: list[LessonParticipant] = []

        for command in sources.commands:
            old = previous_parts.get(command.card_id)
            card = sources.cards.get(command.card_id)
            keep_snapshot = sources.preserve_snapshot and old is not None
            preserve_response = (
                previous is not None
                and previous.confirmation
                and confirmation
                and not rescheduled
                and not reset
                and old is not None
            )
            require_active = (
                previous is None
                or not keep_snapshot
                or rescheduled
                or reset
                or confirmation
                and not previous.confirmation
            )

            if require_active and (card is None or card.archived):
                raise LessonError("student_card_archived" if card else "student_card_not_found")

            if keep_snapshot and old is not None:
                participant = replace(
                    old,
                    state=ReplyState.NOT_REQUIRED,
                    deadline=None,
                    response_by=None,
                    replied_at=None,
                )
            else:
                profile = (
                    await unit.cards.find_profile(command.card_id, command.profile_id)
                    if command.profile_id
                    else None
                )

                if command.profile_id is not None and profile is None:
                    raise LessonError("student_profile_not_found")

                amount = command.price

                if amount is None and command.card_id in sources.group_prices:
                    amount = LessonPrice(sources.group_prices[command.card_id])

                if amount is None and profile is not None:
                    amount = LessonPrice(profile.amount)

                if amount is None:
                    amount = default_price

                if amount is None:
                    raise LessonError("lesson_price_required")

                if card is None:
                    raise LessonError("student_card_not_found")

                participant = LessonParticipant(
                    command.card_id,
                    card.name,
                    amount,
                    command.profile_id,
                    profile.subject if profile else None,
                )

            if old is not None:
                participant = replace(
                    participant,
                    cancelled=old.cancelled,
                    cancellation_reason=old.cancellation_reason,
                )

            if participant.cancelled:
                result.append(participant)

                continue

            if preserve_response and old is not None:
                participant = replace(
                    participant,
                    state=old.state,
                    deadline=old.deadline,
                    response_by=old.response_by,
                    replied_at=old.replied_at,
                )
            elif confirmation:
                recipient = await unit.cards.recipient(command.card_id)

                if recipient.connected:
                    if recipient.account_id is None:
                        raise LessonError("confirmation_responsible_required")

                    participant = replace(
                        participant,
                        state=ReplyState.PENDING,
                        deadline=min(now + self.policy.confirmation_lifetime, conditions.starts_at),
                    )

            result.append(participant)

        return tuple(result)


def fingerprint_value(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()

    if isinstance(value, (UUID, Decimal)):
        return str(value)

    raise TypeError("Неподдерживаемый тип команды занятия")


def request_fingerprint(command: LessonDraft) -> str:
    values = asdict(command)

    values.pop("request_id")

    if values["participants"] is not None:
        values["participants"] = sorted(
            values["participants"], key=lambda item: str(item["card_id"])
        )

    return sha256(
        json.dumps(
            values, default=fingerprint_value, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


class LessonCreationService:
    def __init__(
        self, persistence: LessonsUnitOfWork, policy: LessonPolicy, clock: Callable[[], datetime]
    ) -> None:
        self.persistence = persistence
        self.policy = policy
        self.clock = clock
        self.participants = LessonParticipantBuilder(policy)

    async def create(self, actor: Actor, command: LessonDraft) -> LessonResult:
        require_teacher(actor)

        fingerprint = request_fingerprint(command)

        async with self.persistence.transaction() as unit:
            if command.request_id is not None:
                existing = await unit.lessons.find_request(actor.account_id, command.request_id)

                if existing is not None:
                    if existing.fingerprint != fingerprint:
                        raise LessonError("lesson_request_conflict")

                    return await with_warnings(unit, existing.lesson, self.policy, self.clock())

            sources = await self.participants.sources(
                unit, actor, command.group_id, command.participants
            )
            preferences = await unit.lessons.preferences(actor.account_id)
            duration = (
                command.duration_minutes
                if command.duration_minutes is not None
                else preferences.duration_minutes
            )
            duration = duration if duration is not None else self.policy.default_duration_minutes

            self.policy.require_duration(duration)

            zone = command.timezone if command.timezone is not None else actor.timezone or "UTC"
            conditions = LessonConditions(
                command.starts_at,
                zone,
                duration,
                command.title,
                command.subject,
                command.delivery_format,
                command.private_notes,
            )
            now = self.clock()
            participants = await self.participants.build(
                unit, sources, conditions, command.confirmation, preferences.price, now
            )
            lesson = Lesson.create(
                actor.account_id,
                conditions,
                participants,
                now,
                group_id=sources.group.id if sources.group else None,
                group_name=sources.group.name if sources.group else None,
                confirmation=command.confirmation,
            )

            if not await unit.lessons.add(lesson, command.request_id, fingerprint):
                existing = (
                    await unit.lessons.find_request(actor.account_id, command.request_id)
                    if command.request_id
                    else None
                )

                if existing is None or existing.fingerprint != fingerprint:
                    raise LessonError("lesson_request_conflict")

                return await with_warnings(unit, existing.lesson, self.policy, self.clock())

            await unit.lessons.append_revision(
                LessonRevision(uuid4(), actor.account_id, now, RevisionKind.CREATED, lesson)
            )

            return await with_warnings(unit, lesson, self.policy, self.clock())


TEXT_FIELDS = frozenset({"title", "subject", "delivery_format", "private_notes"})


class LessonChangeService:
    def __init__(
        self, persistence: LessonsUnitOfWork, policy: LessonPolicy, clock: Callable[[], datetime]
    ) -> None:
        self.persistence = persistence
        self.policy = policy
        self.clock = clock
        self.participants = LessonParticipantBuilder(policy)

    async def update(self, actor: Actor, lesson_id: UUID, command: LessonPatch) -> LessonResult:
        async with self.persistence.transaction() as unit:
            return await self.update_in_transaction(unit, actor, lesson_id, command)

    async def update_in_transaction(
        self,
        unit: LessonTransaction,
        actor: Actor,
        lesson_id: UUID,
        command: LessonPatch,
        *,
        audit_actor_id: UUID | None = None,
    ) -> LessonResult:
        initial = await owned_lesson(unit, actor, lesson_id)
        sources = await self.participants.sources(
            unit, actor, initial.group_id, command.participants, initial
        )
        current = await owned_lesson(unit, actor, lesson_id, lock=True)
        now = self.clock()

        current.require_editable(now, command.expected_version)

        if command.text_changes.keys() - TEXT_FIELDS:
            raise LessonError("invalid_lesson_data")

        conditions = replace(current.conditions, **command.text_changes)

        if command.starts_at is not None:
            conditions = replace(conditions, starts_at=command.starts_at)

        if command.timezone is not None:
            conditions = replace(conditions, timezone=command.timezone)

        if command.duration_minutes is not None:
            conditions = replace(conditions, duration_minutes=command.duration_minutes)

        self.policy.require_duration(conditions.duration_minutes)

        confirmation = (
            current.confirmation if command.confirmation is None else command.confirmation
        )
        preferences = await unit.lessons.preferences(actor.account_id)
        participants = await self.participants.build(
            unit,
            sources,
            conditions,
            confirmation,
            preferences.price,
            now,
            previous=current,
            reset=command.reset_confirmations,
        )
        changed = current.revise(
            conditions, participants, confirmation, now, command.expected_version
        )

        await unit.lessons.save(changed)
        await unit.lessons.mark_exception(changed.id)
        await unit.lessons.append_revision(
            LessonRevision(
                uuid4(), audit_actor_id or actor.account_id, now, RevisionKind.UPDATED, changed
            )
        )

        return await with_warnings(unit, changed, self.policy, self.clock())

    async def set_meeting_url(
        self, actor: Actor, lesson_id: UUID, expected_version: int, meeting_url: str | None
    ) -> LessonResult:
        async with self.persistence.transaction() as unit:
            current = await owned_lesson(unit, actor, lesson_id, lock=True)
            now = self.clock()
            changed = current.change_meeting_url(meeting_url, now, expected_version)

            if changed is not current:
                await unit.lessons.save(changed)
                await unit.lessons.append_revision(
                    LessonRevision(uuid4(), actor.account_id, now, RevisionKind.UPDATED, changed)
                )

            return LessonResult(changed, now)

    async def remove(self, actor: Actor, lesson_id: UUID, expected_version: int) -> None:
        async with self.persistence.transaction() as unit:
            initial = await owned_lesson(unit, actor, lesson_id)

            for card_id in sorted(participant.card_id for participant in initial.participants):
                await unit.cards.find_owned(card_id, actor.account_id, lock=True)

            await unit.lessons.lock_calendar(actor.account_id)

            current = await owned_lesson(unit, actor, lesson_id, lock=True)
            now = self.clock()
            changed = current.remove(now, expected_version)

            await unit.lessons.save(changed)
            await unit.lessons.mark_exception(changed.id)
            await unit.lessons.append_revision(
                LessonRevision(uuid4(), actor.account_id, now, RevisionKind.DELETED, changed)
            )


class LessonCancellationService:
    def __init__(
        self, persistence: LessonsUnitOfWork, policy: LessonPolicy, clock: Callable[[], datetime]
    ) -> None:
        self.persistence = persistence
        self.policy = policy
        self.clock = clock

    async def change(
        self,
        actor: Actor,
        lesson_id: UUID,
        expected_version: int,
        cancelled: bool,
        reason: str | None,
        card_id: UUID | None = None,
    ) -> LessonResult:
        async with self.persistence.transaction() as unit:
            return await self.change_in_transaction(
                unit, actor, lesson_id, expected_version, cancelled, reason, card_id
            )

    async def change_in_transaction(
        self,
        unit: LessonTransaction,
        actor: Actor,
        lesson_id: UUID,
        expected_version: int,
        cancelled: bool,
        reason: str | None,
        card_id: UUID | None = None,
    ) -> LessonResult:
        initial = await owned_lesson(unit, actor, lesson_id)
        builder = LessonParticipantBuilder(self.policy)
        sources = await builder.sources(unit, actor, initial.group_id, None, initial)
        current = await owned_lesson(unit, actor, lesson_id, lock=True)
        now = self.clock()
        changed = current.change_cancellation(cancelled, reason, now, expected_version, card_id)

        if changed == current:
            return await with_warnings(unit, changed, self.policy, now)

        if not cancelled:
            restore_sources = replace(
                sources,
                commands=tuple(
                    command
                    for command in sources.commands
                    if card_id is None or command.card_id == card_id
                ),
            )
            parts = await builder.build(
                unit,
                restore_sources,
                changed.conditions,
                changed.confirmation,
                None,
                now,
                previous=changed,
                reset=True,
            )

            if card_id is not None:
                by_id = {part.card_id: part for part in parts}
                parts = tuple(
                    by_id[part.card_id] if part.card_id == card_id else part
                    for part in changed.participants
                )

            changed = replace(changed, participants=parts)

        await unit.lessons.save(changed)
        await unit.lessons.mark_exception(changed.id)
        await unit.lessons.append_revision(
            LessonRevision(
                uuid4(),
                actor.account_id,
                now,
                RevisionKind.CANCELLED if cancelled else RevisionKind.RESTORED,
                changed,
            )
        )

        return await with_warnings(unit, changed, self.policy, now)


class LessonCompletionService:
    def __init__(
        self,
        persistence: LessonsUnitOfWork,
        policy: LessonPolicy,
        clock: Callable[[], datetime],
        preparation: LessonCalendarPreparation,
    ) -> None:
        self.persistence = persistence
        self.policy = policy
        self.clock = clock
        self.preparation = preparation

    async def complete(
        self,
        actor: Actor,
        lesson_id: UUID,
        expected_version: int,
        outcome: LessonOutcome,
        attendance: dict[UUID, Attendance],
        notes: str | None,
        payments: dict[UUID, tuple[LessonPrice, date]] | None = None,
    ) -> LessonResult:
        async with self.persistence.transaction() as unit:
            initial = await owned_lesson(unit, actor, lesson_id)

            for card_id in sorted(part.card_id for part in initial.participants):
                await unit.cards.find_owned(card_id, actor.account_id, lock=True)

            await unit.lessons.lock_calendar(actor.account_id)

            current = await owned_lesson(unit, actor, lesson_id, lock=True)
            now = self.clock()
            changed = current.complete(outcome, attendance, notes, now, expected_version)

            if payments:
                if (
                    current.outcome is not LessonOutcome.UNRECORDED
                    or await unit.lessons.list_payments(
                        actor.account_id, None, None, None, 1, lesson_id
                    )
                ):
                    raise LessonError("lesson_payment_conflict")

                for card_id, (amount, day) in payments.items():
                    if day > now.astimezone(ZoneInfo(actor.timezone or "UTC")).date():
                        raise LessonError("invalid_lesson_completion")

                    participant = changed.charge_participant(card_id)

                    if amount.amount > participant.price.amount:
                        raise LessonError("invalid_lesson_price")

                    payment = LessonPayment(
                        uuid4(),
                        lesson_id,
                        card_id,
                        participant.name,
                        changed.conditions.starts_at,
                        amount,
                        day,
                        legacy=False,
                        lesson_title=changed.conditions.title or changed.conditions.subject,
                    )

                    if not await unit.lessons.add_payment_entry(payment):
                        raise LessonError("lesson_payment_conflict")

            await unit.lessons.save(changed)
            await unit.lessons.mark_exception(changed.id)
            await unit.lessons.append_revision(
                LessonRevision(uuid4(), actor.account_id, now, RevisionKind.COMPLETED, changed)
            )

            return LessonResult(changed, now)

    async def unfinished(
        self, actor: Actor, start: datetime, end: datetime, limit: int, after_id: UUID | None
    ) -> list[LessonResult]:
        require_teacher(actor)

        start, end = require_range(start, end, limit, self.policy)

        now = self.clock()

        if start >= now:
            return []

        await self.preparation.prepare(actor, start, min(end, now))

        async with self.persistence.transaction() as unit:
            lessons = await unit.lessons.unfinished(
                actor.account_id, start, end, now, after_id, limit + 1
            )

            return [LessonResult(lesson, now) for lesson in lessons]


class TeachingPreferencesService:
    def __init__(self, persistence: LessonsUnitOfWork, policy: LessonPolicy) -> None:
        self.persistence = persistence
        self.policy = policy

    async def get(self, actor: Actor) -> TeachingPreferences:
        require_teacher(actor)

        async with self.persistence.transaction() as unit:
            return await unit.lessons.preferences(actor.account_id)

    async def update(self, actor: Actor, command: PreferencesPatch) -> TeachingPreferences:
        require_teacher(actor)

        if not command.fields or command.fields - {"price", "duration_minutes"}:
            raise LessonError("invalid_lesson_data")

        if "duration_minutes" in command.fields and command.duration_minutes is not None:
            self.policy.require_duration(command.duration_minutes)

        async with self.persistence.transaction() as unit:
            await unit.lessons.lock_calendar(actor.account_id)

            preferences = await unit.lessons.preferences(actor.account_id)

            if "price" in command.fields:
                preferences = replace(preferences, price=command.price)

            if "duration_minutes" in command.fields:
                preferences = replace(preferences, duration_minutes=command.duration_minutes)

            await unit.lessons.save_preferences(actor.account_id, preferences)

            return preferences


class LessonQueryService:
    def __init__(
        self,
        persistence: LessonsUnitOfWork,
        policy: LessonPolicy,
        clock: Callable[[], datetime],
        preparation: LessonCalendarPreparation | None = None,
    ) -> None:
        self.persistence = persistence
        self.policy = policy
        self.clock = clock
        self.preparation = preparation

    async def get(self, actor: Actor, lesson_id: UUID) -> LessonResult:
        async with self.persistence.transaction() as unit:
            lesson = await owned_lesson(unit, actor, lesson_id)

            return await with_warnings(unit, lesson, self.policy, self.clock())

    async def list_lessons(
        self,
        actor: Actor,
        start: datetime,
        end: datetime,
        cursor: LessonCursor | None,
        limit: int,
        group_id: UUID | None = None,
    ) -> list[LessonResult]:
        require_teacher(actor)

        start, end = require_range(start, end, limit, self.policy)

        if self.preparation is not None:
            await self.preparation.prepare(actor, start, end)

        async with self.persistence.transaction() as unit:
            lessons = await unit.lessons.for_teacher(
                actor.account_id, start, end, cursor, limit + 1, group_id
            )
            now = self.clock()

            return [LessonResult(lesson, now) for lesson in lessons]

    async def history(
        self, actor: Actor, lesson_id: UUID, after_id: UUID | None, limit: int
    ) -> list[LessonRevision]:
        require_limit(limit, self.policy)

        async with self.persistence.transaction() as unit:
            await owned_lesson(unit, actor, lesson_id, include_deleted=True)

            return await unit.lessons.history(lesson_id, after_id, limit + 1)

    def own_view(
        self,
        actor: Actor,
        card: CardReference,
        recipient: ConfirmationRecipient,
        lesson: Lesson,
        now: datetime,
    ) -> OwnLesson:
        participant = next((part for part in lesson.participants if part.card_id == card.id), None)

        if participant is None:
            raise LessonError("lesson_not_found")

        can_reply = (
            not card.archived
            and not lesson.cancelled
            and not participant.cancelled
            and recipient.account_id == actor.account_id
            and recipient.role is actor.role
            and participant.deadline is not None
            and participant.deadline > now
            and lesson.conditions.starts_at > now
        )

        return OwnLesson(lesson, card.id, can_reply, now, card_archived=card.archived)

    async def get_own(self, actor: Actor, card_id: UUID, lesson_id: UUID) -> OwnLesson:
        if actor.role not in {Role.STUDENT, Role.ADULT}:
            raise LessonError("lesson_participant_required")

        async with self.persistence.transaction() as unit:
            card = await unit.cards.find_accessible(card_id, actor, include_archived=True)

            if card is None:
                raise LessonError("lesson_not_found")

            lesson = await unit.lessons.find(lesson_id, card.teacher_id)

            if lesson is None:
                raise LessonError("lesson_not_found")

            recipient = await unit.cards.recipient(card_id)

            return self.own_view(actor, card, recipient, lesson, self.clock())

    async def list_own(
        self,
        actor: Actor,
        card_id: UUID,
        start: datetime,
        end: datetime,
        cursor: LessonCursor | None,
        limit: int,
        group_id: UUID | None = None,
    ) -> list[OwnLesson]:
        if actor.role not in {Role.STUDENT, Role.ADULT}:
            raise LessonError("lesson_participant_required")

        start, end = require_range(start, end, limit, self.policy)

        if self.preparation is not None:
            await self.preparation.prepare(actor, start, end, card_id)

        async with self.persistence.transaction() as unit:
            card = await unit.cards.find_accessible(card_id, actor, include_archived=True)

            if card is None:
                raise LessonError("lesson_not_found")

            lessons = await unit.lessons.for_card(
                card_id, card.teacher_id, start, end, cursor, limit + 1, group_id
            )

            recipient = await unit.cards.recipient(card_id)
            now = self.clock()

            return [self.own_view(actor, card, recipient, lesson, now) for lesson in lessons]

    async def list_for_group(
        self,
        actor: Actor,
        group_id: UUID,
        start: datetime,
        end: datetime,
        cursor: LessonCursor | None,
        limit: int,
    ) -> list[LessonResult]:
        require_teacher(actor)

        start, end = require_range(start, end, limit, self.policy)

        if self.preparation is not None:
            await self.preparation.prepare(actor, start, end)

        async with self.persistence.transaction() as unit:
            if await unit.groups.find(group_id, actor.account_id, lock=False) is None:
                raise LessonError("group_not_found")

            lessons = await unit.lessons.for_teacher(
                actor.account_id, start, end, cursor, limit + 1, group_id
            )
            now = self.clock()

            return [LessonResult(lesson, now) for lesson in lessons]


class LessonReplyService:
    def __init__(self, persistence: LessonsUnitOfWork, clock: Callable[[], datetime]) -> None:
        self.persistence = persistence
        self.clock = clock

    async def reply(
        self,
        actor: Actor,
        card_id: UUID,
        lesson_id: UUID,
        answer: ReplyState,
        expected_version: int,
    ) -> OwnLesson:
        if actor.role not in {Role.STUDENT, Role.ADULT}:
            raise LessonError("lesson_participant_required")

        async with self.persistence.transaction() as unit:
            card = await unit.cards.find_accessible(card_id, actor)

            if card is None:
                raise LessonError("lesson_not_found")

            locked = await unit.cards.find_owned(card.id, card.teacher_id, lock=True)

            if locked is None or locked.archived:
                raise LessonError("lesson_not_found")

            recipient = await unit.cards.recipient(card_id)

            if recipient.account_id != actor.account_id or recipient.role is not actor.role:
                raise LessonError("lesson_response_forbidden")

            lesson = await unit.lessons.find(lesson_id, card.teacher_id, lock=True)

            if lesson is None:
                raise LessonError("lesson_not_found")

            now = self.clock()
            changed = lesson.reply(
                card_id, answer, actor.account_id, now, expected_version=expected_version
            )

            if changed != lesson:
                await unit.lessons.save(changed)
                await unit.lessons.mark_response_exception(changed.id, card_id)
                await unit.lessons.append_revision(
                    LessonRevision(uuid4(), actor.account_id, now, RevisionKind.REPLY, changed)
                )

            return OwnLesson(changed, card_id, True, now)


class LessonRequestService:
    def __init__(
        self,
        persistence: LessonsUnitOfWork,
        policy: LessonPolicy,
        clock: Callable[[], datetime],
        changes: LessonChangeService,
        cancellation: LessonCancellationService,
    ) -> None:
        self.persistence = persistence
        self.policy = policy
        self.clock = clock
        self.changes = changes
        self.cancellation = cancellation

    async def accessible(
        self,
        unit: LessonTransaction,
        actor: Actor,
        lesson_id: UUID,
        card_id: UUID | None,
        *,
        write: bool,
    ) -> Lesson:
        if card_id is None:
            require_teacher(actor)

            lesson = await unit.lessons.find(lesson_id, actor.account_id)
        else:
            if actor.role not in {Role.STUDENT, Role.ADULT}:
                raise LessonError("lesson_participant_required")

            card = await unit.cards.find_accessible(card_id, actor)

            if card is None or card.archived:
                raise LessonError("lesson_not_found")

            lesson = await unit.lessons.find(lesson_id, card.teacher_id)

        if lesson is None or (
            card_id is not None and not any(part.card_id == card_id for part in lesson.participants)
        ):
            raise LessonError("lesson_not_found")

        if not write:
            return lesson

        for identifier in sorted(part.card_id for part in lesson.participants):
            await unit.cards.find_owned(identifier, lesson.teacher_id, lock=True)

        if lesson.group_id is not None:
            await unit.groups.find(lesson.group_id, lesson.teacher_id, lock=True)

        await unit.lessons.lock_calendar(lesson.teacher_id)

        locked = await unit.lessons.find(lesson.id, lesson.teacher_id, lock=True)

        if locked is None:
            raise LessonError("lesson_not_found")

        if locked.version != lesson.version:
            raise LessonError("lesson_conflict")

        if card_id is not None:
            card = await unit.cards.find_accessible(card_id, actor)
            recipient = await unit.cards.recipient(card_id)

            if card is None or card.archived:
                raise LessonError("lesson_not_found")

            if recipient.account_id != actor.account_id or recipient.role is not actor.role:
                raise LessonError("lesson_response_forbidden")

        return locked

    async def create(
        self,
        actor: Actor,
        card_id: UUID,
        lesson_id: UUID,
        expected_version: int,
        kind: ChangeKind,
        reason: str | None,
        proposed_start: datetime | None,
    ) -> LessonChangeRequest:
        async with self.persistence.transaction() as unit:
            lesson = await self.accessible(unit, actor, lesson_id, card_id, write=True)
            request = LessonChangeRequest.create(
                lesson,
                card_id,
                actor.account_id,
                kind,
                reason,
                proposed_start,
                self.clock(),
                expected_version,
            )

            await unit.requests.add(request)

            return request

    async def list_requests(
        self,
        actor: Actor,
        lesson_id: UUID,
        card_id: UUID | None,
        after_id: UUID | None,
        limit: int,
    ) -> list[LessonChangeRequest]:
        require_limit(limit, self.policy)

        async with self.persistence.transaction() as unit:
            await self.accessible(unit, actor, lesson_id, card_id, write=False)

            return await unit.requests.list_for_lesson(lesson_id, card_id, after_id, limit + 1)

    async def decide(
        self,
        actor: Actor,
        lesson_id: UUID,
        request_id: UUID,
        state: ChangeState,
        expected_version: int,
        card_id: UUID | None = None,
        starts_at: datetime | None = None,
    ) -> LessonChangeRequest:
        async with self.persistence.transaction() as unit:
            lesson = await self.accessible(unit, actor, lesson_id, card_id, write=True)
            request = await unit.requests.find(lesson_id, request_id)

            if request is None or (card_id is not None and request.card_id != card_id):
                raise LessonError("lesson_change_request_not_found")

            if card_id is not None and (
                state is not ChangeState.WITHDRAWN or request.author_id != actor.account_id
            ):
                raise LessonError("lesson_response_forbidden")

            if card_id is None and state not in {ChangeState.ACCEPTED, ChangeState.REJECTED}:
                raise LessonError("invalid_lesson_change_request")

            lesson.require_editable(self.clock(), expected_version)

            if request.lesson_version != lesson.version:
                raise LessonError("lesson_change_request_conflict")

            changed = request.decide(state, actor.account_id, self.clock())

            if state is ChangeState.ACCEPTED:
                recipient = await unit.cards.recipient(request.card_id)

                if recipient.account_id != request.author_id:
                    raise LessonError("lesson_change_request_conflict")

                if request.kind is ChangeKind.CANCEL:
                    await self.cancellation.change_in_transaction(
                        unit,
                        actor,
                        lesson_id,
                        expected_version,
                        True,
                        request.reason,
                        request.card_id if lesson.collective else None,
                    )
                else:
                    selected = starts_at or request.proposed_start

                    if selected is None:
                        raise LessonError("invalid_lesson_change_request")

                    await self.changes.update_in_transaction(
                        unit, actor, lesson_id, LessonPatch(expected_version, starts_at=selected)
                    )

            await unit.requests.save(changed)

            return changed


class LessonPaymentService:
    def __init__(self, persistence: LessonsUnitOfWork, policy: LessonPolicy) -> None:
        self.persistence = persistence
        self.policy = policy

    async def list(
        self, actor: Actor, start: datetime, end: datetime, after_id: UUID | None, limit: int
    ) -> list[LessonPayment]:
        require_teacher(actor)

        start, end = require_range(start, end, limit, self.policy)

        async with self.persistence.transaction() as unit:
            return await unit.lessons.list_payments(
                actor.account_id, start, end, after_id, limit + 1
            )

    async def for_lesson(
        self, actor: Actor, lesson_id: UUID, after_id: UUID | None, limit: int
    ) -> list[LessonPayment]:
        require_limit(limit, self.policy)

        async with self.persistence.transaction() as unit:
            await owned_lesson(unit, actor, lesson_id, include_deleted=True)

            return await unit.lessons.list_payments(
                actor.account_id, None, None, after_id, limit + 1, lesson_id
            )

    async def record(
        self, actor: Actor, lesson_id: UUID, card_id: UUID, received: LessonPrice
    ) -> LessonPayment:
        async with self.persistence.transaction() as unit:
            lesson = await owned_lesson(unit, actor, lesson_id, lock=True, include_deleted=True)
            existing = await unit.lessons.find_payment(lesson_id, card_id)

            if existing is not None:
                if not existing.deleted and existing.received == received:
                    return existing

                payment = replace(
                    existing, received=received, revision=existing.revision + 1, deleted=False
                )
            else:
                participant = next(
                    (part for part in lesson.participants if part.card_id == card_id), None
                )

                if participant is None or lesson.deleted:
                    raise LessonError("lesson_not_found")

                payment = LessonPayment(
                    uuid4(),
                    lesson_id,
                    card_id,
                    participant.name,
                    lesson.conditions.starts_at,
                    received,
                    lesson_title=lesson.conditions.title or lesson.conditions.subject,
                )

            await unit.lessons.save_payment(payment)

            return payment

    async def remove(self, actor: Actor, lesson_id: UUID, card_id: UUID) -> None:
        async with self.persistence.transaction() as unit:
            await owned_lesson(unit, actor, lesson_id, lock=True, include_deleted=True)

            await unit.lessons.remove_payment(lesson_id, card_id)

    async def history(
        self, actor: Actor, start: date, end: date, after_id: UUID | None, limit: int
    ) -> list[LessonPayment]:
        require_teacher(actor)
        require_limit(limit, self.policy)

        if not 0 < (end - start).days <= self.policy.max_range_days:
            raise LessonError("invalid_lesson_range")

        async with self.persistence.transaction() as unit:
            return await unit.lessons.list_payment_history(
                actor.account_id, start, end, after_id, limit + 1
            )

    async def outstanding(
        self, actor: Actor, after: tuple[datetime, UUID, UUID] | None, limit: int
    ) -> list[LessonReceivable]:
        require_teacher(actor)
        require_limit(limit, self.policy)

        async with self.persistence.transaction() as unit:
            return await unit.lessons.list_receivables(actor.account_id, after, limit + 1)

    async def payment_months(self, actor: Actor) -> list[PaymentMonth]:
        require_teacher(actor)

        async with self.persistence.transaction() as unit:
            return await unit.lessons.payment_months(actor.account_id)

    async def unpaid_lesson_count(self, actor: Actor) -> int:
        require_teacher(actor)

        async with self.persistence.transaction() as unit:
            return await unit.lessons.count_unpaid_lessons(actor.account_id)

    async def lesson_balances(self, actor: Actor, lesson_id: UUID) -> list[LessonReceivable]:
        async with self.persistence.transaction() as unit:
            await owned_lesson(unit, actor, lesson_id, include_deleted=True)

            return await unit.lessons.list_receivables(
                actor.account_id, None, self.policy.max_participants, lesson_id
            )

    async def record_entry(
        self,
        actor: Actor,
        lesson_id: UUID,
        card_id: UUID,
        payment_id: UUID,
        draft: PaymentEntryDraft,
    ) -> LessonPayment:
        async with self.persistence.transaction() as unit:
            lesson = await owned_lesson(unit, actor, lesson_id, lock=True, include_deleted=True)
            existing = await unit.lessons.find_payment_entry(lesson_id, card_id, payment_id)

            if existing is not None:
                changed = existing.record_amount(
                    draft.amount, draft.received_on, draft.expected_revision
                )

                if changed is not existing:
                    await unit.lessons.save_payment_entry(changed)

                return changed

            if draft.expected_revision is not None:
                raise LessonError("lesson_payment_not_found")

            if draft.received_on is None:
                raise LessonError("lesson_payment_date_required")

            participant = lesson.charge_participant(card_id)

            if draft.expected_balance is not None:
                rows = await unit.lessons.list_receivables(
                    actor.account_id, None, self.policy.max_participants, lesson_id
                )
                balance = next((row.balance for row in rows if row.card_id == card_id), None)

                if (
                    balance is None
                    or balance != draft.expected_balance
                    or draft.amount.amount > balance
                ):
                    raise LessonError("lesson_payment_conflict")

            payment = LessonPayment(
                payment_id,
                lesson_id,
                card_id,
                participant.name,
                lesson.conditions.starts_at,
                draft.amount,
                draft.received_on,
                legacy=False,
                lesson_title=lesson.conditions.title or lesson.conditions.subject,
            )

            if not await unit.lessons.add_payment_entry(payment):
                raise LessonError("lesson_payment_conflict")

            return payment

    async def remove_entry(
        self, actor: Actor, lesson_id: UUID, card_id: UUID, payment_id: UUID, expected_revision: int
    ) -> None:
        async with self.persistence.transaction() as unit:
            await owned_lesson(unit, actor, lesson_id, lock=True, include_deleted=True)

            existing = await unit.lessons.find_payment_entry(lesson_id, card_id, payment_id)

            if existing is not None:
                removed = existing.remove(expected_revision)

                if removed is not existing:
                    await unit.lessons.save_payment_entry(removed)


@dataclass(frozen=True)
class LessonServices:
    creation: LessonCreationService
    changes: LessonChangeService
    queries: LessonQueryService
    replies: LessonReplyService
    preferences: TeachingPreferencesService
    policy: LessonPolicy
    cancellation: LessonCancellationService
    requests: LessonRequestService
    completion: LessonCompletionService
    payments: LessonPaymentService
