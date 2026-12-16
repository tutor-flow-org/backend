"""Сценарии серий, материализация и календарная подготовка."""

import json
from asyncio import to_thread
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from tutorflow.modules.identity import Actor, Role
from tutorflow.modules.scheduling.application.lesson_contracts import LessonDraft, LessonRevision
from tutorflow.modules.scheduling.application.lesson_service import (
    LessonParticipantBuilder,
    owned_lesson,
    require_range,
    require_teacher,
)
from tutorflow.modules.scheduling.application.series_contracts import (
    OccurrenceState,
    OwnSeriesResult,
    PreparedOccurrence,
    RecurrenceDraft,
    SeriesChange,
    SeriesCreate,
    SeriesResult,
    SeriesRevision,
    SeriesTransaction,
    SeriesUnitOfWork,
)
from tutorflow.modules.scheduling.domain.exceptions import LessonError
from tutorflow.modules.scheduling.domain.lessons import Lesson, LessonConditions, ReplyState
from tutorflow.modules.scheduling.domain.policies import LessonPolicy, SeriesPolicy
from tutorflow.modules.scheduling.domain.recurrence import (
    RecurrenceConflict,
    RecurrenceOccurrence,
    RecurrenceRule,
)
from tutorflow.modules.scheduling.domain.series import (
    LessonSeries,
    SeriesOccurrence,
    SeriesPause,
    SeriesSegment,
)
from tutorflow.modules.scheduling.domain.values import RevisionKind


@dataclass(frozen=True)
class NewOccurrence:
    segment: SeriesSegment
    occurrence: RecurrenceOccurrence


@dataclass(frozen=True)
class SuppressionChange:
    lesson_id: UUID
    suppressed: bool


@dataclass(frozen=True)
class MaterializationPlan:
    changes: tuple[NewOccurrence | SuppressionChange, ...]
    conflicts: tuple[RecurrenceConflict, ...]


class SeriesMaterializer:
    def __init__(self, policy: SeriesPolicy) -> None:
        self.policy = policy

    def require_budget(self, count: int) -> None:
        if count > self.policy.expansion_limit:
            raise LessonError("series_expansion_limit")

    async def save_change(
        self, unit: SeriesTransaction, lesson: Lesson, actor_id: UUID, now: datetime
    ) -> None:
        await unit.lessons.save(lesson)
        await unit.lessons.append_revision(
            LessonRevision(
                uuid4(),
                actor_id,
                now,
                RevisionKind.DELETED if lesson.deleted else RevisionKind.UPDATED,
                lesson,
            )
        )

    def build_lesson(
        self, series: LessonSeries, segment: SeriesSegment, occurrence: RecurrenceOccurrence
    ) -> Lesson:
        conditions = replace(
            segment.template.conditions,
            starts_at=occurrence.starts_at,
            timezone=segment.rule.timezone,
            duration_minutes=occurrence.duration_minutes,
        )
        participants = tuple(
            replace(participant, deadline=occurrence.starts_at)
            if participant.state in {ReplyState.ACCEPTED, ReplyState.DECLINED}
            else replace(participant, deadline=min(participant.deadline, occurrence.starts_at))
            if participant.deadline is not None
            else participant
            for participant in segment.template.participants
        )

        return replace(
            segment.template,
            id=uuid5(series.id, f"{segment.id}:{occurrence.local_date.isoformat()}"),
            conditions=conditions,
            participants=participants,
            version=1,
            deleted=False,
            series_id=series.id,
            original_date=occurrence.local_date,
        )

    async def plan(
        self,
        series: LessonSeries,
        existing: list[OccurrenceState],
        start: datetime,
        end: datetime,
        now: datetime,
    ) -> MaterializationPlan:
        self.require_budget(len(existing))

        by_key = {(item.segment_id, item.local_date): item for item in existing}
        preserved_dates = {item.local_date for item in existing if item.customized}
        conflicts: list[RecurrenceConflict] = []
        prepared = 0
        changes: list[NewOccurrence | SuppressionChange] = []

        for segment in series.segments:
            duration = max(
                (slot.duration_minutes for slot in segment.rule.weekly_slots),
                default=segment.rule.duration_minutes,
            )

            try:
                preceding = start - timedelta(minutes=duration)
            except OverflowError:
                preceding = datetime.min.replace(tzinfo=UTC)

            left = max(preceding, segment.effective_at, series.created_at)
            right = min(end, segment.until_at) if segment.until_at else end

            if right <= left:
                continue

            result = await to_thread(
                segment.rule.expand,
                left,
                right,
                self.policy.expansion_limit,
                self.policy.scan_limit,
            )

            conflicts.extend(result.conflicts)

            for occurrence in result.occurrences:
                if occurrence.ends_at <= start:
                    continue

                prepared += 1

                self.require_budget(prepared)

                old = by_key.get((segment.id, occurrence.local_date))

                if old is not None and old.customized:
                    continue

                if old is None and occurrence.local_date in preserved_dates:
                    continue

                paused = series.paused(occurrence.starts_at)

                if old is not None:
                    if old.starts_at <= now:
                        continue

                    if paused != old.suppressed:
                        changes.append(SuppressionChange(old.lesson_id, paused))

                    continue

                if paused:
                    continue

                changes.append(NewOccurrence(segment, occurrence))

        return MaterializationPlan(tuple(changes), tuple(conflicts))

    async def read_prepared(
        self,
        unit: SeriesTransaction,
        series: LessonSeries,
        start: datetime,
        end: datetime,
        now: datetime,
    ) -> tuple[RecurrenceConflict, ...] | None:
        states = await unit.series.preparation_state(
            series, start, end, self.policy.expansion_limit + 1
        )

        if states is None:
            return None

        plan = await self.plan(series, states, start, end, now)

        return None if plan.changes else plan.conflicts

    async def prepare(
        self,
        unit: SeriesTransaction,
        series: LessonSeries,
        start: datetime,
        end: datetime,
        now: datetime,
        actor_id: UUID,
    ) -> tuple[RecurrenceConflict, ...]:
        existing = await unit.series.occurrences(
            series.id, start=start, end=end, limit=self.policy.expansion_limit + 1
        )
        plan = await self.plan(
            series,
            [
                OccurrenceState(
                    item.lesson.id,
                    item.segment_id,
                    item.local_date,
                    item.lesson.conditions.starts_at,
                    item.customized,
                    item.suppressed,
                )
                for item in existing
            ],
            start,
            end,
            now,
        )
        lessons = {item.lesson.id: item.lesson for item in existing}
        pending: list[PreparedOccurrence] = []

        for change in plan.changes:
            if isinstance(change, SuppressionChange):
                if pending:
                    await unit.series.add_prepared(pending)
                    pending.clear()

                old = lessons[change.lesson_id]
                changed = replace(old, deleted=change.suppressed, version=old.version + 1)

                await self.save_change(unit, changed, actor_id, now)
                await unit.series.set_suppressed(old.id, change.suppressed)

                continue

            segment = change.segment
            occurrence = change.occurrence
            lesson = self.build_lesson(series, segment, occurrence)
            fingerprint = sha256(str(lesson.id).encode()).hexdigest()

            pending.append(
                PreparedOccurrence(
                    SeriesOccurrence(series.id, segment.id, occurrence.local_date, lesson),
                    fingerprint,
                    LessonRevision(uuid4(), actor_id, now, RevisionKind.CREATED, lesson),
                )
            )

            if len(pending) >= 100:
                await unit.series.add_prepared(pending)
                pending.clear()

        if pending:
            await unit.series.add_prepared(pending)

        return plan.conflicts


@dataclass(frozen=True)
class SeriesRuntime:
    persistence: SeriesUnitOfWork
    lesson_policy: LessonPolicy
    policy: SeriesPolicy
    clock: Callable[[], datetime]
    materializer: SeriesMaterializer


def participant_ids(series: LessonSeries) -> tuple[UUID, ...]:
    return tuple(
        sorted(
            {part.card_id for segment in series.segments for part in segment.template.participants}
        )
    )


async def owned_series(
    unit: SeriesTransaction, actor: Actor, series_id: UUID, *, lock: bool = False
) -> LessonSeries:
    require_teacher(actor)

    series = await unit.series.find(series_id, actor.account_id, lock=lock)

    if series is None:
        raise LessonError("series_not_found")

    return series


async def lock_series(
    unit: SeriesTransaction, actor: Actor, series_id: UUID, expected_version: int | None = None
) -> LessonSeries:
    initial = await owned_series(unit, actor, series_id)

    await unit.cards.find_owned_many(participant_ids(initial), actor.account_id, lock=True)

    await unit.lessons.lock_calendar(actor.account_id)

    current = await owned_series(unit, actor, series_id, lock=True)

    if expected_version is not None:
        current.require_version(expected_version)

    return current


async def save_series(
    unit: SeriesTransaction, series: LessonSeries, actor_id: UUID, now: datetime, kind: str
) -> None:
    await unit.series.save(series)
    await unit.series.append_revision(SeriesRevision(uuid4(), actor_id, now, kind, series))


def validate_rule(rule: RecurrenceRule, runtime: SeriesRuntime) -> None:
    runtime.lesson_policy.require_duration(rule.duration_minutes)

    for slot in rule.weekly_slots:
        runtime.lesson_policy.require_duration(slot.duration_minutes)


async def create_template(
    unit: SeriesTransaction,
    actor: Actor,
    draft: LessonDraft,
    runtime: SeriesRuntime,
    extra_card_ids: tuple[UUID, ...] = (),
) -> Lesson:
    if draft.request_id is not None:
        raise LessonError("invalid_series_rule")

    builder = LessonParticipantBuilder(runtime.lesson_policy)
    sources = await builder.sources(
        unit, actor, draft.group_id, draft.participants, extra_card_ids=extra_card_ids
    )
    preferences = await unit.lessons.preferences(actor.account_id)
    duration = (
        draft.duration_minutes
        or preferences.duration_minutes
        or runtime.lesson_policy.default_duration_minutes
    )

    runtime.lesson_policy.require_duration(duration)

    conditions = LessonConditions(
        draft.starts_at,
        draft.timezone or actor.timezone or "UTC",
        duration,
        draft.title,
        draft.subject,
        draft.delivery_format,
        draft.private_notes,
    )
    now = runtime.clock()
    participants = await builder.build(
        unit, sources, conditions, draft.confirmation, preferences.price, now
    )

    return Lesson.create(
        actor.account_id,
        conditions,
        participants,
        now,
        group_id=sources.group.id if sources.group else None,
        group_name=sources.group.name if sources.group else None,
        confirmation=draft.confirmation,
    )


def command_value(value: object) -> str:
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise LessonError("invalid_series_rule")

        return value.astimezone(UTC).isoformat()

    if isinstance(value, (date, time)):
        return value.isoformat()

    if isinstance(value, (UUID, Decimal)):
        return str(value)

    raise TypeError("Неподдерживаемый тип команды серии")


def series_fingerprint(command: SeriesCreate) -> str:
    value = asdict(command)

    value.pop("request_id")

    return sha256(
        json.dumps(value, default=command_value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class SeriesCreationService:
    def __init__(self, runtime: SeriesRuntime) -> None:
        self.runtime = runtime

    async def create(self, actor: Actor, command: SeriesCreate) -> SeriesResult:
        require_teacher(actor)

        if (command.lesson is None) == (command.source_lesson_id is None):
            raise LessonError("invalid_series_rule")

        fingerprint = series_fingerprint(command)

        async with self.runtime.persistence.transaction() as unit:
            if command.request_id is not None:
                old = await unit.series.find_request(actor.account_id, command.request_id)

                if old:
                    if old.fingerprint != fingerprint:
                        raise LessonError("series_request_conflict")

                    return SeriesResult(old.series, self.runtime.clock())

            source = None

            if command.lesson is not None:
                template = await create_template(unit, actor, command.lesson, self.runtime)
            else:
                assert command.source_lesson_id is not None

                initial = await owned_lesson(unit, actor, command.source_lesson_id)

                builder = LessonParticipantBuilder(self.runtime.lesson_policy)
                sources = await builder.sources(unit, actor, initial.group_id, None, initial)
                source = await owned_lesson(unit, actor, command.source_lesson_id, lock=True)

                source.require_editable(self.runtime.clock(), command.source_version or 0)

                if source.series_id is not None:
                    raise LessonError("series_conflict")

                parts = await builder.build(
                    unit,
                    sources,
                    source.conditions,
                    source.confirmation,
                    None,
                    self.runtime.clock(),
                    previous=source,
                    reset=True,
                )
                template = replace(source, participants=parts, meeting_url=None)

            rule = (
                command.rule.resolve(template.conditions)
                if isinstance(command.rule, RecurrenceDraft)
                else command.rule
            )

            validate_rule(rule, self.runtime)

            now = self.runtime.clock()

            if rule.first_date < now.astimezone(ZoneInfo(rule.timezone)).date():
                raise LessonError("series_past_change")

            segment = SeriesSegment(uuid4(), rule, template, now)
            series = LessonSeries(uuid4(), actor.account_id, now, (segment,))

            if not await unit.series.add(series, command.request_id, fingerprint):
                old = (
                    await unit.series.find_request(actor.account_id, command.request_id)
                    if command.request_id
                    else None
                )

                if old is None or old.fingerprint != fingerprint:
                    raise LessonError("series_request_conflict")

                return SeriesResult(old.series, self.runtime.clock())

            if source is not None:
                local_day = source.conditions.starts_at.astimezone(ZoneInfo(rule.timezone)).date()
                slot = rule.slot_on(local_day)
                moment, conflict = rule.resolve(local_day, slot.starts_at) if slot else (None, None)

                if (
                    conflict
                    or moment != source.conditions.starts_at
                    or slot is None
                    or slot.duration_minutes != source.conditions.duration_minutes
                ):
                    raise LessonError("series_source_mismatch")

                linked = replace(
                    template,
                    series_id=series.id,
                    original_date=local_day,
                    version=source.version + 1,
                )

                await unit.lessons.save(linked)
                await unit.series.link(SeriesOccurrence(series.id, segment.id, local_day, linked))
                await unit.lessons.append_revision(
                    LessonRevision(uuid4(), actor.account_id, now, RevisionKind.UPDATED, linked)
                )

            await unit.series.append_revision(
                SeriesRevision(uuid4(), actor.account_id, now, "created", series)
            )

            conflicts = await self.runtime.materializer.prepare(
                unit, series, now, now + self.runtime.policy.horizon, now, actor.account_id
            )

            return SeriesResult(series, now, conflicts=conflicts)


class SeriesChangeService:
    def __init__(self, runtime: SeriesRuntime) -> None:
        self.runtime = runtime

    async def update(self, actor: Actor, series_id: UUID, command: SeriesChange) -> SeriesResult:
        async with self.runtime.persistence.transaction() as unit:
            initial = await owned_series(unit, actor, series_id)
            cutoff = command.effective_at or self.runtime.clock()

            if cutoff.utcoffset() is None or cutoff < self.runtime.clock():
                if command.effective_at is not None:
                    raise LessonError("series_past_change")

                cutoff = self.runtime.clock()

            base = next(
                (segment for segment in reversed(initial.segments) if segment.contains(cutoff)),
                initial.segments[-1],
            )
            selected_rule = command.rule or base.rule

            builder = LessonParticipantBuilder(self.runtime.lesson_policy)
            template = None
            sources = None

            if command.lesson is not None:
                template = await create_template(
                    unit, actor, command.lesson, self.runtime, participant_ids(initial)
                )
            elif command.refresh_group:
                if base.template.group_id is None:
                    raise LessonError("group_not_found")

                draft = LessonDraft(
                    self.runtime.clock() + self.runtime.lesson_policy.confirmation_lifetime,
                    base.rule.timezone,
                    base.template.conditions.duration_minutes,
                    group_id=base.template.group_id,
                    title=base.template.conditions.title,
                    subject=base.template.conditions.subject,
                    delivery_format=base.template.conditions.delivery_format,
                    private_notes=base.template.conditions.private_notes,
                    confirmation=base.template.confirmation,
                )
                template = await create_template(
                    unit, actor, draft, self.runtime, participant_ids(initial)
                )
            else:
                sources = await builder.sources(
                    unit,
                    actor,
                    base.template.group_id,
                    None,
                    base.template,
                    extra_card_ids=participant_ids(initial),
                )

            current = await owned_series(unit, actor, series_id, lock=True)

            current.require_version(command.expected_version)

            now = self.runtime.clock()
            cutoff = cutoff if command.effective_at is not None else now

            if template is None:
                assert sources is not None

                active = next(
                    (segment for segment in reversed(current.segments) if segment.contains(cutoff)),
                    current.segments[-1],
                )
                anchor = replace(
                    active.template.conditions,
                    starts_at=now + self.runtime.lesson_policy.confirmation_lifetime,
                )
                parts = await builder.build(
                    unit,
                    sources,
                    anchor,
                    active.template.confirmation,
                    None,
                    now,
                    previous=active.template,
                    reset=True,
                )
                template = replace(active.template, conditions=anchor, participants=parts)

            rule = (
                selected_rule.resolve(template.conditions, base.rule)
                if isinstance(selected_rule, RecurrenceDraft)
                else selected_rule
            )

            validate_rule(rule, self.runtime)

            occurrences = await unit.series.occurrences(
                series_id, start=cutoff, limit=self.runtime.policy.expansion_limit + 1
            )
            future = [item for item in occurrences if item.lesson.conditions.starts_at > now]

            self.runtime.materializer.require_budget(len(occurrences))

            impact = current.impact(
                future, preserve_exceptions=not command.overwrite_exceptions, start=cutoff
            )

            if command.preview:
                return SeriesResult(current, now, impact)

            impact.require_confirmation(command.allow_confirmed)

            for item in future:
                if item.customized and not command.overwrite_exceptions:
                    continue

                if not item.lesson.deleted:
                    await self.runtime.materializer.save_change(
                        unit,
                        replace(item.lesson, deleted=True, version=item.lesson.version + 1),
                        actor.account_id,
                        now,
                    )

                await unit.series.retire(item.lesson.id)

                if item.customized:
                    await unit.series.set_customized(item.lesson.id, False)

            changed = current.replace_future(
                SeriesSegment(uuid4(), rule, template, cutoff), now, command.expected_version
            )

            await save_series(unit, changed, actor.account_id, now, "updated")

            conflicts = await self.runtime.materializer.prepare(
                unit, changed, now, now + self.runtime.policy.horizon, now, actor.account_id
            )

            return SeriesResult(changed, now, impact, conflicts)


class SeriesPauseService:
    def __init__(self, runtime: SeriesRuntime) -> None:
        self.runtime = runtime

    async def pause(
        self,
        actor: Actor,
        series_id: UUID,
        expected_version: int,
        pause: SeriesPause,
        *,
        preview: bool,
        allow_confirmed: bool,
    ) -> SeriesResult:
        async with self.runtime.persistence.transaction() as unit:
            current = await lock_series(unit, actor, series_id, expected_version)
            now = self.runtime.clock()
            changed = current.pause(pause, now, expected_version)
            occurrences = await unit.series.occurrences(
                series_id,
                start=pause.starts_at,
                end=pause.ends_at,
                limit=self.runtime.policy.expansion_limit + 1,
            )

            self.runtime.materializer.require_budget(len(occurrences))

            affected = [
                item
                for item in occurrences
                if item.lesson.conditions.starts_at > now
                and pause.contains(item.lesson.conditions.starts_at)
            ]
            impact = current.impact(
                affected,
                preserve_exceptions=False,
                start=pause.starts_at,
                end=pause.ends_at,
            )

            if preview:
                return SeriesResult(current, now, impact)

            impact.require_confirmation(allow_confirmed)

            for item in affected:
                if not item.lesson.deleted:
                    await self.runtime.materializer.save_change(
                        unit,
                        replace(item.lesson, deleted=True, version=item.lesson.version + 1),
                        actor.account_id,
                        now,
                    )
                    await unit.series.set_suppressed(item.lesson.id, True)

            await save_series(unit, changed, actor.account_id, now, "paused")

            return SeriesResult(changed, now, impact)

    async def resume(
        self, actor: Actor, series_id: UUID, pause_id: UUID, expected_version: int
    ) -> SeriesResult:
        async with self.runtime.persistence.transaction() as unit:
            current = await lock_series(unit, actor, series_id, expected_version)
            now = self.runtime.clock()
            changed = current.resume(pause_id, now, expected_version)
            occurrences = await unit.series.occurrences(
                series_id, start=now, limit=self.runtime.policy.expansion_limit + 1
            )

            self.runtime.materializer.require_budget(len(occurrences))

            for item in occurrences:
                if (
                    not item.suppressed
                    or not item.lesson.deleted
                    or item.lesson.conditions.starts_at <= now
                    or changed.paused(item.lesson.conditions.starts_at)
                ):
                    continue

                segment = next(
                    (part for part in changed.segments if part.id == item.segment_id), None
                )

                if not item.customized and (
                    segment is None or not segment.contains(item.lesson.conditions.starts_at)
                ):
                    continue

                await self.runtime.materializer.save_change(
                    unit,
                    replace(item.lesson, deleted=False, version=item.lesson.version + 1),
                    actor.account_id,
                    now,
                )
                await unit.series.set_suppressed(item.lesson.id, False)

            await save_series(unit, changed, actor.account_id, now, "resumed")

            conflicts = await self.runtime.materializer.prepare(
                unit, changed, now, now + self.runtime.policy.horizon, now, actor.account_id
            )

            return SeriesResult(changed, now, conflicts=conflicts)

    async def remove(
        self,
        actor: Actor,
        series_id: UUID,
        expected_version: int,
        *,
        preview: bool,
        allow_confirmed: bool,
    ) -> SeriesResult:
        async with self.runtime.persistence.transaction() as unit:
            current = await lock_series(unit, actor, series_id, expected_version)
            now = self.runtime.clock()
            occurrences = await unit.series.occurrences(
                series_id, start=now, limit=self.runtime.policy.expansion_limit + 1
            )

            self.runtime.materializer.require_budget(len(occurrences))

            future = [item for item in occurrences if item.lesson.conditions.starts_at > now]
            impact = current.impact(future, preserve_exceptions=False, start=now)

            if preview:
                return SeriesResult(current, now, impact)

            impact.require_confirmation(allow_confirmed)

            for item in future:
                if not item.lesson.deleted:
                    await self.runtime.materializer.save_change(
                        unit,
                        replace(item.lesson, deleted=True, version=item.lesson.version + 1),
                        actor.account_id,
                        now,
                    )

                await unit.series.retire(item.lesson.id)

            changed = current.remove(now, expected_version)

            await save_series(unit, changed, actor.account_id, now, "deleted")

            return SeriesResult(changed, now, impact)


class SeriesQueryService:
    def __init__(self, runtime: SeriesRuntime) -> None:
        self.runtime = runtime

    async def list_series(
        self, actor: Actor, limit: int, after_id: UUID | None = None
    ) -> list[SeriesResult]:
        require_teacher(actor)
        self.runtime.lesson_policy.page_size(limit)

        async with self.runtime.persistence.transaction() as unit:
            rows = await unit.series.list_series(actor.account_id, limit + 1, after_id)
            now = self.runtime.clock()

            return [SeriesResult(row, now) for row in rows]

    async def get(
        self,
        actor: Actor,
        series_id: UUID,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> SeriesResult:
        now = self.runtime.clock()
        start = start or now
        end = end or start + min(
            self.runtime.policy.horizon, timedelta(days=self.runtime.lesson_policy.max_range_days)
        )

        start, end = require_range(start, end, 1, self.runtime.lesson_policy)

        async with self.runtime.persistence.transaction() as unit:
            series = await owned_series(unit, actor, series_id)
            conflicts = await self.runtime.materializer.read_prepared(
                unit, series, start, end, self.runtime.clock()
            )

        if conflicts is not None:
            return SeriesResult(series, self.runtime.clock(), conflicts=conflicts)

        async with self.runtime.persistence.transaction() as unit:
            series = await lock_series(unit, actor, series_id)
            conflicts = await self.runtime.materializer.prepare(
                unit, series, start, end, self.runtime.clock(), actor.account_id
            )

            return SeriesResult(series, self.runtime.clock(), conflicts=conflicts)

    async def history(
        self, actor: Actor, series_id: UUID, limit: int, after_id: UUID | None = None
    ) -> list[SeriesRevision]:
        self.runtime.lesson_policy.page_size(limit)

        async with self.runtime.persistence.transaction() as unit:
            await owned_series(unit, actor, series_id)

            return await unit.series.history(series_id, after_id, limit + 1)

    async def own(self, actor: Actor, card_id: UUID, series_id: UUID) -> OwnSeriesResult:
        if actor.role not in {Role.STUDENT, Role.ADULT}:
            raise LessonError("lesson_participant_required")

        async with self.runtime.persistence.transaction() as unit:
            card = await unit.cards.find_accessible(card_id, actor, include_archived=True)

            if card is None:
                raise LessonError("series_not_found")

            series = await unit.series.find(series_id, card.teacher_id)

            if series is None or not any(
                part.card_id == card_id
                for segment in series.segments
                for part in segment.template.participants
            ):
                raise LessonError("series_not_found")

            recipient = await unit.cards.recipient(card_id)
            now = self.runtime.clock()
            has_open_request = any(
                part.card_id == card_id and part.deadline is not None and part.deadline > now
                for segment in series.segments
                if segment.until_at is None or segment.until_at > now
                for part in segment.template.participants
            )
            can_reply = (
                not card.archived
                and not series.deleted
                and recipient.account_id == actor.account_id
                and recipient.role is actor.role
                and has_open_request
            )

            return OwnSeriesResult(SeriesResult(series, now), card_id, can_reply)


class SeriesCalendarPreparation:
    def __init__(self, runtime: SeriesRuntime) -> None:
        self.runtime = runtime

    async def prepare(
        self, actor: Actor, start: datetime, end: datetime, card_id: UUID | None = None
    ) -> None:
        start, end = require_range(start, end, 1, self.runtime.lesson_policy)

        async with self.runtime.persistence.transaction() as unit:
            owner_id = actor.account_id

            if card_id is not None:
                if actor.role not in {Role.STUDENT, Role.ADULT}:
                    raise LessonError("lesson_participant_required")

                card = await unit.cards.find_accessible(card_id, actor, include_archived=True)

                if card is None:
                    raise LessonError("lesson_not_found")

                owner_id = card.teacher_id
            else:
                require_teacher(actor)

            rows = await unit.series.list_series(
                owner_id, self.runtime.policy.query_series_limit + 1, card_id=card_id
            )

        if len(rows) > self.runtime.policy.query_series_limit:
            raise LessonError("series_expansion_limit")

        for series in rows:
            async with self.runtime.persistence.transaction() as unit:
                conflicts = await self.runtime.materializer.read_prepared(
                    unit, series, start, end, self.runtime.clock()
                )

            if conflicts is not None:
                if conflicts:
                    raise LessonError("series_time_conflict")

                continue

            # При необходимости записи повторно читаем состояние после тех же
            # блокировок, что и при остальных изменениях календаря.
            async with self.runtime.persistence.transaction() as unit:
                await unit.cards.find_owned_many(participant_ids(series), owner_id, lock=True)

                await unit.lessons.lock_calendar(owner_id)

                current = await unit.series.find(series.id, owner_id, lock=True)

                if current is None:
                    continue

                conflicts = await self.runtime.materializer.prepare(
                    unit, current, start, end, self.runtime.clock(), actor.account_id
                )

            if conflicts:
                raise LessonError("series_time_conflict")


class SeriesReplyService:
    def __init__(self, runtime: SeriesRuntime) -> None:
        self.runtime = runtime

    async def reply(
        self,
        actor: Actor,
        card_id: UUID,
        series_id: UUID,
        answer: ReplyState,
        expected_version: int,
    ) -> OwnSeriesResult:
        if actor.role not in {Role.STUDENT, Role.ADULT}:
            raise LessonError("lesson_participant_required")

        if answer not in {ReplyState.ACCEPTED, ReplyState.DECLINED}:
            raise LessonError("invalid_lesson_reply")

        async with self.runtime.persistence.transaction() as unit:
            card = await unit.cards.find_accessible(card_id, actor)

            if card is None:
                raise LessonError("series_not_found")

            locked = await unit.cards.find_owned(card_id, card.teacher_id, lock=True)

            if locked is None or locked.archived:
                raise LessonError("series_not_found")

            recipient = await unit.cards.recipient(card_id)

            if recipient.account_id != actor.account_id or recipient.role is not actor.role:
                raise LessonError("lesson_response_forbidden")

            await unit.lessons.lock_calendar(card.teacher_id)

            series = await unit.series.find(series_id, card.teacher_id, lock=True)

            if series is None:
                raise LessonError("series_not_found")

            now = self.runtime.clock()
            revised = series.reply(card_id, answer, actor.account_id, now, expected_version)

            if revised == series:
                return OwnSeriesResult(SeriesResult(series, now), card_id, True)

            overrides = await unit.series.response_overrides(series_id, card_id)
            occurrences = await unit.series.occurrences(
                series_id, start=now, limit=self.runtime.policy.expansion_limit + 1
            )

            self.runtime.materializer.require_budget(len(occurrences))

            for occurrence in occurrences:
                if (
                    occurrence.customized
                    or occurrence.lesson.id in overrides
                    or occurrence.lesson.deleted
                ):
                    continue

                lesson = await unit.lessons.find(occurrence.lesson.id, card.teacher_id, lock=True)

                if lesson is None or lesson.conditions.starts_at <= now:
                    continue

                part = next((item for item in lesson.participants if item.card_id == card_id), None)

                if part is None:
                    continue

                participant = replace(
                    part,
                    state=answer,
                    deadline=lesson.conditions.starts_at,
                    response_by=actor.account_id,
                    replied_at=now,
                )
                participants = tuple(
                    participant if item.card_id == card_id else item for item in lesson.participants
                )

                await self.runtime.materializer.save_change(
                    unit, replace(lesson, participants=participants), actor.account_id, now
                )

            await save_series(unit, revised, actor.account_id, now, "reply")

            return OwnSeriesResult(SeriesResult(revised, now), card_id, True)


@dataclass(frozen=True)
class SeriesServices:
    creation: SeriesCreationService
    changes: SeriesChangeService
    pauses: SeriesPauseService
    queries: SeriesQueryService
    replies: SeriesReplyService
    calendar: SeriesCalendarPreparation
    policy: LessonPolicy
