"""Приглашения и доступ взрослых к карточкам."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from tutorflow.modules.identity import Actor, Principal, PublicProfile, Role

from .access import (
    connected_adult_card,
    owned_card,
    require_adult,
    require_page_size,
    require_teacher,
)
from .contracts import (
    AdultInvitationPreview,
    AdultLearningProfile,
    AdultStudent,
    InvitationTokens,
    IssuedInvitation,
    StudentRequests,
    StudentsTransaction,
    StudentsUnitOfWork,
)
from .domain import (
    AdultAccessPolicy,
    Connection,
    Invitation,
    StudentCard,
    StudentError,
    StudentPolicy,
)
from .invitations import load_active_invitation
from .responsibilities import assign_initial_responsibility


class AdultService:
    def __init__(
        self,
        persistence: StudentsUnitOfWork,
        tokens: InvitationTokens,
        requests: StudentRequests,
        policy: StudentPolicy,
        access_policy: AdultAccessPolicy,
        clock: Callable[[], datetime],
    ) -> None:
        self.persistence = persistence
        self.tokens = tokens
        self.requests = requests
        self.policy = policy
        self.access_policy = access_policy
        self.clock = clock

    async def create(
        self, unit: StudentsTransaction, card: StudentCard, welcome: str | None
    ) -> IssuedInvitation:
        card.require_active()

        await unit.adults.purge_expired_invitations(card.id)

        self.access_policy.require_invitation_space(
            await unit.adults.count_connections(card.id),
            len(await unit.adults.list_invitations(card.id)),
        )

        now = self.clock()
        token = self.tokens.new_token()
        invitation = Invitation(
            uuid4(),
            card.id,
            self.tokens.digest(token),
            now,
            now + self.policy.invitation_lifetime,
            welcome,
            None,
        )

        await unit.adults.save_invitation(invitation)

        return IssuedInvitation(invitation.id, token, invitation.expires_at)

    async def issue(self, actor: Actor, card_id: UUID, welcome: str | None) -> IssuedInvitation:
        require_teacher(actor)

        await self.requests.issue(actor.account_id)

        async with self.persistence.transaction() as unit:
            card = await owned_card(unit.students, actor, card_id)

            return await self.create(unit, card, welcome)

    async def reissue(self, actor: Actor, card_id: UUID, invitation_id: UUID) -> IssuedInvitation:
        require_teacher(actor)

        await self.requests.issue(actor.account_id)

        async with self.persistence.transaction() as unit:
            card = await owned_card(unit.students, actor, card_id)
            previous = await unit.adults.find_card_invitation(card.id, invitation_id)

            if previous is None:
                raise StudentError("adult_invitation_not_found")

            await unit.adults.revoke_invitation(card.id, previous.id)

            return await self.create(unit, card, previous.welcome)

    async def revoke(self, actor: Actor, card_id: UUID, invitation_id: UUID) -> None:
        async with self.persistence.transaction() as unit:
            card = await owned_card(unit.students, actor, card_id)

            await unit.adults.revoke_invitation(card.id, invitation_id)

    async def list(self, actor: Actor, card_id: UUID) -> list[Invitation]:
        async with self.persistence.transaction() as unit:
            card = await owned_card(unit.students, actor, card_id, lock=False)

            return await unit.adults.list_invitations(card.id)

    async def get_active(
        self, unit: StudentsTransaction, token: str
    ) -> tuple[StudentCard, Invitation]:
        card, invitation = await load_active_invitation(
            unit.students, unit.adults, self.tokens, self.clock, token
        )

        self.access_policy.require_connection_space(await unit.adults.count_connections(card.id))

        return card, invitation

    async def preview(self, token: str, ip: str) -> AdultInvitationPreview:
        await self.requests.access(ip)

        async with self.persistence.transaction() as unit:
            card, invitation = await self.get_active(unit, token)
            teacher = await unit.accounts.profile(card.teacher_id)

            if teacher is None:
                raise StudentError("invitation_invalid")

            return AdultInvitationPreview(
                card.teacher_id,
                teacher.display_name,
                card.name,
                invitation.welcome,
                invitation.expires_at,
            )

    async def connect(
        self, unit: StudentsTransaction, card: StudentCard, invitation: Invitation, account_id: UUID
    ) -> Connection:
        student = await unit.students.find_connection(card.id)

        if student is not None and student.account_id == account_id:
            raise StudentError("self_connection_forbidden")

        if await unit.accounts.activate_role(account_id, Role.ADULT) is None:
            raise StudentError("authentication_required")

        invitation.require_for(card, self.clock())
        self.access_policy.require_connection_space(await unit.adults.count_connections(card.id))

        if await unit.adults.find_connection(card.id, account_id) is not None:
            raise StudentError("adult_already_connected")

        if not await unit.adults.consume_invitation(invitation.id):
            raise StudentError("invitation_invalid")

        connection = Connection(card.id, card.teacher_id, account_id)

        await unit.adults.add_connection(connection)
        await assign_initial_responsibility(unit, card.id, account_id, self.clock())

        return connection

    async def accept(self, actor: Principal, token: str, ip: str) -> Connection:
        await self.requests.access(ip)

        async with self.persistence.transaction() as unit:
            card, invitation = await self.get_active(unit, token)

            return await self.connect(unit, card, invitation, actor.account_id)

    async def disconnect(self, actor: Actor, card_id: UUID) -> None:
        async with self.persistence.transaction() as unit:
            card = await connected_adult_card(unit, actor, card_id)

            await unit.accounts.lock_profile(actor.account_id, Role.ADULT)
            await unit.adults.delete_connection(card.id, actor.account_id)

    async def disconnect_owned(self, actor: Actor, card_id: UUID, account_id: UUID) -> None:
        async with self.persistence.transaction() as unit:
            card = await owned_card(unit.students, actor, card_id)

            if await unit.adults.find_connection(card.id, account_id) is None:
                raise StudentError("adult_connection_not_found")

            await unit.accounts.lock_profile(account_id, Role.ADULT)
            await unit.adults.delete_connection(card.id, account_id)

    async def adults(self, actor: Actor, card_id: UUID) -> list[PublicProfile]:
        async with self.persistence.transaction() as unit:
            card = await owned_card(unit.students, actor, card_id, lock=False)
            connections = await unit.adults.list_connections(card.id)
            profiles = await unit.accounts.profiles([item.account_id for item in connections])

            return [
                profiles[item.account_id] for item in connections if item.account_id in profiles
            ]

    async def students(self, actor: Actor, after_id: UUID | None, limit: int) -> list[AdultStudent]:
        require_adult(actor)
        require_page_size(limit)

        async with self.persistence.transaction() as unit:
            cards = await unit.adults.list_student_cards(actor.account_id, after_id, limit + 1)
            teachers = await unit.accounts.profiles([card.teacher_id for card in cards])
            responsible = await unit.students.scheduling_responsibilities(
                actor.account_id, [card.id for card in cards if not card.archived]
            )

        return [
            AdultStudent(
                card.id,
                card.name,
                card.teacher_id,
                teachers[card.teacher_id].display_name if card.teacher_id in teachers else None,
                card.archived,
                card.id in responsible,
            )
            for card in cards
        ]

    async def profiles(
        self, actor: Actor, card_id: UUID, after_id: UUID | None, limit: int
    ) -> list[AdultLearningProfile]:
        require_adult(actor)
        require_page_size(limit)

        async with self.persistence.transaction() as unit:
            await connected_adult_card(unit, actor, card_id)

            return await unit.adults.list_learning_profiles(card_id, after_id, limit + 1)
