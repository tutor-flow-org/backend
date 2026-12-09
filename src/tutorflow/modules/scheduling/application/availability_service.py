"""Публикации доступности, свободные слоты и бронирование."""

from asyncio import to_thread
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from tutorflow.modules.identity import Actor, Role
from tutorflow.modules.scheduling.application.availability_contracts import (
    AvailabilityTransaction,
    AvailabilityUnitOfWork,
    PublicationDraft,
    StudentHours,
)
from tutorflow.modules.scheduling.application.lesson_contracts import LessonPatch, LessonRevision
from tutorflow.modules.scheduling.application.lesson_service import (
    LessonChangeService,
    owned_lesson,
    require_limit,
    require_range,
    require_teacher,
)
from tutorflow.modules.scheduling.application.series_service import SeriesRuntime
from tutorflow.modules.scheduling.domain.availability import (
    AvailabilityAudience,
    AvailabilityPublication,
    AvailableSlot,
    BookingMode,
    BusyInterval,
    TimeWindow,
    available_slots,
    free_intervals,
    padded_range,
)
from tutorflow.modules.scheduling.domain.availability_policy import AvailabilityPolicy
from tutorflow.modules.scheduling.domain.bookings import Booking, BookingState
from tutorflow.modules.scheduling.domain.exceptions import LessonError
from tutorflow.modules.scheduling.domain.lessons import Lesson, LessonConditions, LessonParticipant
from tutorflow.modules.scheduling.domain.policies import LessonPolicy
from tutorflow.modules.scheduling.domain.values import RevisionKind
from tutorflow.modules.students import CardReference


@dataclass(frozen=True)
class AvailabilityRuntime:
    persistence: AvailabilityUnitOfWork
    policy: AvailabilityPolicy
    lesson_policy: LessonPolicy
    series: SeriesRuntime
    clock: Callable[[], datetime]

    async def card(
        self, unit: AvailabilityTransaction, actor: Actor, card_id: UUID, *, write: bool = False
    ) -> CardReference:
        if actor.role is Role.TEACHER:
            card = await unit.cards.find_owned(card_id, actor.account_id, lock=write)
        elif actor.role in {Role.STUDENT, Role.ADULT}:
            card = await unit.cards.find_accessible(card_id, actor)

            if card is not None and write:
                await unit.cards.find_owned(card.id, card.teacher_id, lock=True)

                card = await unit.cards.find_accessible(card_id, actor)
        else:
            raise LessonError("lesson_participant_required")

        if card is None or card.archived:
            raise LessonError("student_card_not_found")

        if write and actor.role is not Role.TEACHER:
            recipient = await unit.cards.recipient(card_id)

            if recipient.account_id != actor.account_id or recipient.role is not actor.role:
                raise LessonError("lesson_response_forbidden")

        return card

    async def publication(
        self, unit: AvailabilityTransaction, teacher_id: UUID, publication_id: UUID
    ) -> AvailabilityPublication:
        publication = await unit.availability.find_publication(publication_id, teacher_id)

        if publication is None or not publication.active:
            raise LessonError("availability_not_found")

        return publication

    async def lock_groups(
        self, unit: AvailabilityTransaction, publication: AvailabilityPublication
    ) -> None:
        for group_id in sorted(publication.audience.group_ids):
            await unit.groups.find(group_id, publication.teacher_id, lock=True)

    async def visible(
        self, unit: AvailabilityTransaction, publication: AvailabilityPublication, card_id: UUID
    ) -> bool:
        if publication.audience.all_connected or card_id in publication.audience.card_ids:
            return True

        for group_id in publication.audience.group_ids:
            group = await unit.groups.find(group_id, publication.teacher_id, lock=False)

            if (
                group is not None
                and not group.archived
                and card_id in await unit.groups.prices(group_id, (card_id,))
            ):
                return True

        return False

    def validate_windows(self, windows: tuple[TimeWindow, ...]) -> None:
        self.policy.require_count(len(windows), self.policy.windows_limit)

        for window in windows:
            if window.ends_at - window.starts_at > timedelta(
                minutes=self.policy.max_window_minutes
            ):
                raise LessonError("invalid_availability")

            if window.recurrence is not None:
                rule = window.recurrence
                maximum = max(
                    (slot.duration_minutes for slot in rule.weekly_slots),
                    default=rule.duration_minutes,
                )

                if maximum > self.policy.max_window_minutes:
                    raise LessonError("invalid_availability")

    async def validate_audience(
        self, unit: AvailabilityTransaction, actor: Actor, publication: AvailabilityPublication
    ) -> None:
        require_teacher(actor)

        self.policy.require_count(
            len(publication.audience.card_ids) + len(publication.audience.group_ids),
            self.policy.windows_limit,
        )

        for card_id in sorted(publication.audience.card_ids):
            await self.card(unit, actor, card_id, write=True)

        for group_id in sorted(publication.audience.group_ids):
            group = await unit.groups.find(group_id, actor.account_id, lock=True)

            if group is None or group.archived:
                raise LessonError("group_not_found")

    async def prepare_calendar(
        self,
        unit: AvailabilityTransaction,
        teacher_id: UUID,
        start: datetime,
        end: datetime,
        actor_id: UUID,
    ) -> None:
        rows = await unit.series.list_series(teacher_id, self.series.policy.query_series_limit + 1)

        self.policy.require_count(len(rows), self.series.policy.query_series_limit)

        for row in sorted(rows, key=lambda item: item.id):
            series = await unit.series.find(row.id, teacher_id, lock=True)

            if series is None:
                continue

            conflicts = await self.series.materializer.prepare(
                unit, series, start, end, self.clock(), actor_id
            )

            if conflicts:
                raise LessonError("series_time_conflict")


class AvailabilitySlotService:
    def __init__(self, runtime: AvailabilityRuntime) -> None:
        self.runtime = runtime

    async def busy(
        self,
        unit: AvailabilityTransaction,
        publication: AvailabilityPublication,
        start: datetime,
        end: datetime,
        exclude_booking: UUID | None = None,
    ) -> tuple[BusyInterval, ...]:
        padded_start, padded_end = padded_range(start, end, self.runtime.policy.max_break_minutes)
        rows = await unit.availability.busy(
            publication.teacher_id,
            padded_start,
            padded_end,
            self.runtime.clock(),
            self.runtime.policy.busy_limit + 1,
            exclude_booking,
            publication.lesson_id,
        )

        self.runtime.policy.require_count(len(rows), self.runtime.policy.busy_limit)

        return rows

    async def require_slot(
        self,
        unit: AvailabilityTransaction,
        publication: AvailabilityPublication,
        start: datetime,
        actor_id: UUID,
        exclude_booking: UUID | None = None,
    ) -> None:
        try:
            end = start + timedelta(minutes=publication.duration_minutes)
        except OverflowError as error:
            raise LessonError("invalid_lesson_range") from error

        padded_start, padded_end = padded_range(start, end, self.runtime.policy.max_break_minutes)

        await self.runtime.prepare_calendar(
            unit, publication.teacher_id, padded_start, padded_end, actor_id
        )

        busy = await self.busy(unit, publication, start, end, exclude_booking)
        slots = await to_thread(
            available_slots,
            publication,
            start,
            end,
            self.runtime.clock(),
            busy,
            self.runtime.policy.slots_limit,
        )

        if not any(slot.starts_at == start for slot in slots):
            raise LessonError("availability_conflict")

        if publication.lesson_id is not None:
            lesson = await unit.lessons.find(publication.lesson_id, publication.teacher_id)

            if lesson is None or lesson.version != publication.lesson_version:
                raise LessonError("availability_conflict")

    async def list_slots(
        self,
        actor: Actor,
        card_id: UUID,
        start: datetime,
        end: datetime,
        publication_id: UUID | None = None,
    ) -> tuple[AvailableSlot, ...]:
        start, end = require_range(start, end, 1, self.runtime.lesson_policy)

        async with self.runtime.persistence.transaction() as unit:
            card = await self.runtime.card(unit, actor, card_id)

            await unit.lessons.lock_calendar(card.teacher_id)

            padded_start, padded_end = padded_range(
                start, end, self.runtime.policy.max_break_minutes
            )

            await self.runtime.prepare_calendar(
                unit, card.teacher_id, padded_start, padded_end, actor.account_id
            )

            if publication_id is None:
                publications = await unit.availability.publications(
                    card.teacher_id, self.runtime.policy.query_publications + 1
                )

                self.runtime.policy.require_count(
                    len(publications), self.runtime.policy.query_publications
                )
            else:
                publications = [
                    await self.runtime.publication(unit, card.teacher_id, publication_id)
                ]

            result: list[AvailableSlot] = []
            busy_by_lesson: dict[UUID | None, tuple[BusyInterval, ...]] = {}

            for publication in publications:
                if not await self.runtime.visible(unit, publication, card_id):
                    continue

                if publication.lesson_id is not None:
                    lesson = await unit.lessons.find(publication.lesson_id, card.teacher_id)

                    if lesson is None or lesson.version != publication.lesson_version:
                        continue

                if publication.lesson_id not in busy_by_lesson:
                    busy_by_lesson[publication.lesson_id] = await self.busy(
                        unit, publication, start, end
                    )

                result.extend(
                    await to_thread(
                        available_slots,
                        publication,
                        start,
                        end,
                        self.runtime.clock(),
                        busy_by_lesson[publication.lesson_id],
                        self.runtime.policy.slots_limit,
                    )
                )

                self.runtime.policy.require_count(len(result), self.runtime.policy.slots_limit)

            return tuple(sorted(result, key=lambda slot: (slot.starts_at, slot.publication_id)))


class PublicationService:
    def __init__(self, runtime: AvailabilityRuntime) -> None:
        self.runtime = runtime

    def build(self, actor: Actor, draft: PublicationDraft) -> AvailabilityPublication:
        require_teacher(actor)

        self.runtime.validate_windows(draft.windows)

        duration = draft.duration_minutes or self.runtime.lesson_policy.default_duration_minutes
        step = draft.step_minutes or duration

        self.runtime.lesson_policy.require_duration(duration)

        if (
            not 1 <= step <= self.runtime.policy.max_window_minutes
            or not 0 <= draft.break_minutes <= self.runtime.policy.max_break_minutes
        ):
            raise LessonError("invalid_availability")

        return AvailabilityPublication(
            uuid4(),
            actor.account_id,
            draft.windows,
            draft.timezone,
            duration,
            step,
            draft.break_minutes,
            draft.price,
            draft.mode,
            draft.audience,
        )

    async def create(self, actor: Actor, draft: PublicationDraft) -> AvailabilityPublication:
        publication = self.build(actor, draft)

        async with self.runtime.persistence.transaction() as unit:
            await self.runtime.validate_audience(unit, actor, publication)
            await unit.lessons.lock_calendar(actor.account_id)
            await unit.availability.save_publication(publication)

            return publication

    async def update(
        self, actor: Actor, publication_id: UUID, expected_version: int, draft: PublicationDraft
    ) -> AvailabilityPublication:
        replacement = self.build(actor, draft)

        async with self.runtime.persistence.transaction() as unit:
            await self.runtime.validate_audience(unit, actor, replacement)
            await unit.lessons.lock_calendar(actor.account_id)

            current = await self.runtime.publication(unit, actor.account_id, publication_id)

            current.require_version(expected_version)

            if current.lesson_id is not None:
                raise LessonError("availability_conflict")

            changed = replace(replacement, id=current.id, version=current.version + 1)

            await unit.availability.invalidate(current.id)
            await unit.availability.save_publication(changed)

            return changed

    async def remove(self, actor: Actor, publication_id: UUID, expected_version: int) -> None:
        require_teacher(actor)

        async with self.runtime.persistence.transaction() as unit:
            await unit.lessons.lock_calendar(actor.account_id)

            current = await self.runtime.publication(unit, actor.account_id, publication_id)
            changed = current.remove(expected_version)

            await unit.availability.invalidate(current.id)
            await unit.availability.save_publication(changed)

    async def list_publications(
        self, actor: Actor, limit: int, after_id: UUID | None
    ) -> list[AvailabilityPublication]:
        require_teacher(actor)
        require_limit(limit, self.runtime.lesson_policy)

        async with self.runtime.persistence.transaction() as unit:
            return await unit.availability.publications(actor.account_id, limit + 1, after_id)

    async def alternatives(
        self, actor: Actor, lesson_id: UUID, expected_version: int, starts: tuple[datetime, ...]
    ) -> AvailabilityPublication:
        require_teacher(actor)

        self.runtime.policy.require_count(len(starts), self.runtime.policy.windows_limit)

        if not starts or len(set(starts)) != len(starts):
            raise LessonError("invalid_availability")

        async with self.runtime.persistence.transaction() as unit:
            initial = await owned_lesson(unit, actor, lesson_id)

            if initial.collective:
                raise LessonError("group_reschedule_forbidden")

            for part in initial.participants:
                await self.runtime.card(unit, actor, part.card_id, write=True)

            await unit.lessons.lock_calendar(actor.account_id)

            lesson = await owned_lesson(unit, actor, lesson_id, lock=True)

            lesson.require_editable(self.runtime.clock(), expected_version)

            if any(start <= self.runtime.clock() for start in starts):
                raise LessonError("invalid_lesson_time")

            duration = lesson.conditions.duration_minutes
            windows = tuple(
                TimeWindow(
                    start, LessonConditions(start, lesson.conditions.timezone, duration).ends_at
                )
                for start in starts
            )
            publication = AvailabilityPublication(
                uuid4(),
                actor.account_id,
                windows,
                lesson.conditions.timezone,
                duration,
                duration,
                0,
                lesson.participants[0].price,
                BookingMode.INSTANT,
                AvailabilityAudience(False, (lesson.participants[0].card_id,)),
                lesson_id=lesson.id,
                lesson_version=lesson.version,
            )

            await unit.availability.save_publication(publication)

            return publication


class BookingService:
    def __init__(
        self,
        runtime: AvailabilityRuntime,
        slots: AvailabilitySlotService,
        changes: LessonChangeService,
    ) -> None:
        self.runtime = runtime
        self.slots = slots
        self.changes = changes

    async def accept(
        self,
        unit: AvailabilityTransaction,
        actor: Actor,
        booking: Booking,
        publication: AvailabilityPublication,
        card: CardReference,
    ) -> Booking:
        if publication.lesson_id is not None:
            result = await self.changes.update_in_transaction(
                unit,
                Actor(card.teacher_id, Role.TEACHER, publication.timezone),
                publication.lesson_id,
                LessonPatch(publication.lesson_version or 0, starts_at=booking.starts_at),
                audit_actor_id=actor.account_id,
            )
            lesson_id = result.lesson.id

            await unit.availability.save_publication(publication.remove(publication.version))
            await unit.availability.invalidate(publication.id)
        else:
            now = self.runtime.clock()
            lesson = Lesson.create(
                card.teacher_id,
                LessonConditions(
                    booking.starts_at, publication.timezone, publication.duration_minutes
                ),
                (LessonParticipant(card.id, card.name, publication.price),),
                now,
            )

            if not await unit.lessons.add(
                lesson, None, sha256(str(booking.id).encode()).hexdigest()
            ):
                raise LessonError("booking_conflict")

            await unit.lessons.append_revision(
                LessonRevision(uuid4(), actor.account_id, now, RevisionKind.CREATED, lesson)
            )

            lesson_id = lesson.id

        return booking.decide(
            BookingState.ACCEPTED, actor.account_id, self.runtime.clock(), lesson_id
        )

    async def book(
        self,
        actor: Actor,
        card_id: UUID,
        publication_id: UUID,
        expected_version: int,
        starts_at: datetime,
        request_id: UUID,
    ) -> Booking:
        if actor.role not in {Role.STUDENT, Role.ADULT}:
            raise LessonError("lesson_participant_required")

        async with self.runtime.persistence.transaction() as unit:
            card = await self.runtime.card(unit, actor, card_id, write=True)
            initial = await unit.availability.find_publication(publication_id, card.teacher_id)

            if initial is None:
                raise LessonError("availability_not_found")

            await self.runtime.lock_groups(unit, initial)
            await unit.lessons.lock_calendar(card.teacher_id)
            await unit.availability.expire(card.teacher_id, self.runtime.clock())

            replay = await unit.availability.find_replay(card.teacher_id, card_id, request_id)

            if replay is not None:
                if (replay.publication_id, replay.publication_version, replay.starts_at) != (
                    publication_id,
                    expected_version,
                    starts_at,
                ):
                    raise LessonError("booking_conflict")

                return replay

            publication = await self.runtime.publication(unit, card.teacher_id, publication_id)

            publication.require_version(expected_version)

            if not await self.runtime.visible(unit, publication, card_id):
                raise LessonError("availability_not_found")

            if (
                publication.mode is BookingMode.APPROVAL
                and await unit.availability.pending_for_card(card.teacher_id, card_id)
            ):
                raise LessonError("booking_pending_limit")

            await self.slots.require_slot(unit, publication, starts_at, actor.account_id)

            booking = Booking.create(
                request_id,
                publication,
                card_id,
                actor.account_id,
                starts_at,
                self.runtime.clock(),
                self.runtime.policy.lifetime,
            )

            if publication.mode is BookingMode.INSTANT:
                booking = await self.accept(unit, actor, booking, publication, card)

            await unit.availability.save_booking(booking)

            return booking

    async def decide(
        self, actor: Actor, booking_id: UUID, state: BookingState, card_id: UUID | None = None
    ) -> Booking:
        if card_id is None:
            require_teacher(actor)
        elif actor.role not in {Role.STUDENT, Role.ADULT} or state is not BookingState.WITHDRAWN:
            raise LessonError("lesson_response_forbidden")

        async with self.runtime.persistence.transaction() as unit:
            if card_id is None:
                initial = await unit.availability.find_booking(booking_id, actor.account_id)

                if initial is None:
                    raise LessonError("booking_not_found")

                card = await unit.cards.find_owned(initial.card_id, actor.account_id, lock=True)
                teacher_id = actor.account_id
            else:
                card = await self.runtime.card(unit, actor, card_id, write=True)
                teacher_id = card.teacher_id
                initial = await unit.availability.find_booking(booking_id, teacher_id, card_id)

                if initial is None:
                    raise LessonError("booking_not_found")

            publication = await unit.availability.find_publication(
                initial.publication_id, teacher_id
            )

            if publication is None:
                raise LessonError("availability_not_found")

            await self.runtime.lock_groups(unit, publication)
            await unit.lessons.lock_calendar(teacher_id)
            await unit.availability.expire(teacher_id, self.runtime.clock())

            current = await unit.availability.find_booking(booking_id, teacher_id, card_id)

            if current is None:
                raise LessonError("booking_not_found")

            if state is BookingState.ACCEPTED:
                if card is None or card.archived:
                    raise LessonError("student_card_not_found")

                recipient = await unit.cards.recipient(card.id)

                if not recipient.connected or recipient.account_id is None:
                    raise LessonError("lesson_response_forbidden")

                publication = await self.runtime.publication(
                    unit, teacher_id, current.publication_id
                )

                publication.require_version(current.publication_version)

                if not await self.runtime.visible(unit, publication, card.id):
                    raise LessonError("availability_not_found")

                await self.slots.require_slot(
                    unit, publication, current.starts_at, actor.account_id, current.id
                )

                changed = await self.accept(unit, actor, current, publication, card)
            else:
                if card_id is None and state is not BookingState.REJECTED:
                    raise LessonError("invalid_availability")

                changed = current.decide(state, actor.account_id, self.runtime.clock())

            await unit.availability.save_booking(changed)

            return changed

    async def list_bookings(
        self, actor: Actor, card_id: UUID | None, after_id: UUID | None, limit: int
    ) -> list[Booking]:
        require_limit(limit, self.runtime.lesson_policy)

        async with self.runtime.persistence.transaction() as unit:
            if card_id is None:
                require_teacher(actor)

                teacher_id = actor.account_id
            else:
                card = await self.runtime.card(unit, actor, card_id)
                teacher_id = card.teacher_id

            await unit.lessons.lock_calendar(teacher_id)
            await unit.availability.expire(teacher_id, self.runtime.clock())

            return await unit.availability.bookings(teacher_id, card_id, after_id, limit + 1)


class StudentHoursService:
    def __init__(self, runtime: AvailabilityRuntime, slots: AvailabilitySlotService) -> None:
        self.runtime = runtime
        self.slots = slots

    async def own(self, actor: Actor, card_id: UUID) -> StudentHours:
        if actor.role not in {Role.STUDENT, Role.ADULT}:
            raise LessonError("lesson_participant_required")

        async with self.runtime.persistence.transaction() as unit:
            await self.runtime.card(unit, actor, card_id)

            return await unit.availability.hours(card_id)

    async def update(
        self,
        actor: Actor,
        card_id: UUID,
        expected_version: int,
        free: tuple[TimeWindow, ...],
        busy: tuple[TimeWindow, ...],
    ) -> StudentHours:
        if actor.role not in {Role.STUDENT, Role.ADULT}:
            raise LessonError("lesson_participant_required")

        self.runtime.validate_windows(free + busy)

        async with self.runtime.persistence.transaction() as unit:
            await self.runtime.card(unit, actor, card_id, write=True)

            current = await unit.availability.hours(card_id)

            if current.version != expected_version:
                raise LessonError("availability_conflict")

            changed = StudentHours(card_id, current.version + 1, free, busy)

            await unit.availability.save_hours(changed)

            return changed

    async def free(
        self, actor: Actor, card_id: UUID, start: datetime, end: datetime
    ) -> tuple[TimeWindow, ...]:
        require_teacher(actor)

        start, end = require_range(start, end, 1, self.runtime.lesson_policy)

        async with self.runtime.persistence.transaction() as unit:
            await self.runtime.card(unit, actor, card_id)

            hours = await unit.availability.hours(card_id)

        return await to_thread(
            free_intervals, hours.free, hours.busy, start, end, self.runtime.policy.slots_limit
        )

    async def matches(
        self, actor: Actor, card_id: UUID, start: datetime, end: datetime
    ) -> tuple[AvailableSlot, ...]:
        free = await self.free(actor, card_id, start, end)
        slots = await self.slots.list_slots(actor, card_id, start, end)

        return tuple(
            slot
            for slot in slots
            if any(
                window.starts_at <= slot.starts_at and window.ends_at >= slot.ends_at
                for window in free
            )
        )


@dataclass(frozen=True)
class AvailabilityServices:
    publications: PublicationService
    slots: AvailabilitySlotService
    bookings: BookingService
    hours: StudentHoursService
    policy: LessonPolicy
