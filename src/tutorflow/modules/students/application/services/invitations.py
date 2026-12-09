"""Выпуск, отзыв и разрешённое предварительное описание приглашения."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from tutorflow.modules.identity.public import Actor
from tutorflow.modules.students.application.contracts import InvitationPreview, IssuedInvitation
from tutorflow.modules.students.application.ports import (
    InvitationLookup,
    InvitationTokens,
    StudentRequests,
    StudentsRepository,
    StudentsTransaction,
    StudentsUnitOfWork,
)
from tutorflow.modules.students.application.services.access import owned_card, require_teacher
from tutorflow.modules.students.domain.entities import Invitation, StudentCard
from tutorflow.modules.students.domain.exceptions import StudentError
from tutorflow.modules.students.domain.policies import StudentPolicy
from tutorflow.modules.students.domain.values import WELCOME_MAX_LENGTH, optional_text


async def load_active_invitation(
    cards: StudentsRepository,
    invitations: InvitationLookup,
    tokens: InvitationTokens,
    clock: Callable[[], datetime],
    token: str,
) -> tuple[StudentCard, Invitation]:
    digest = tokens.digest(token)
    invitation = await invitations.find_invitation(digest)

    if invitation is None:
        raise StudentError("invitation_invalid")

    card = await cards.find_card(invitation.card_id, lock=True)
    invitation = await invitations.find_invitation(digest)

    if card is None or invitation is None:
        raise StudentError("invitation_invalid")

    invitation.require_for(card, clock())

    return card, invitation


class InvitationService:
    def __init__(
        self,
        persistence: StudentsUnitOfWork,
        tokens: InvitationTokens,
        requests: StudentRequests,
        policy: StudentPolicy,
        clock: Callable[[], datetime],
    ) -> None:
        self.persistence = persistence
        self.tokens = tokens
        self.requests = requests
        self.policy = policy
        self.clock = clock

    async def issue(self, actor: Actor, card_id: UUID, welcome: str | None) -> IssuedInvitation:
        require_teacher(actor)

        message = optional_text(welcome, WELCOME_MAX_LENGTH)

        await self.requests.issue(actor.account_id)

        async with self.persistence.transaction() as unit:
            card = await owned_card(unit.students, actor, card_id)

            card.require_active()

            if await unit.students.find_connection(card.id) is not None:
                raise StudentError("student_already_connected")

            token = self.tokens.new_token()
            now = self.clock()
            invitation = Invitation(
                uuid4(),
                card.id,
                self.tokens.digest(token),
                now,
                now + self.policy.invitation_lifetime,
                message,
                None,
            )

            await unit.students.save_invitation(invitation)

        return IssuedInvitation(invitation.id, token, invitation.expires_at)

    async def revoke(self, actor: Actor, card_id: UUID) -> None:
        async with self.persistence.transaction() as unit:
            card = await owned_card(unit.students, actor, card_id)

            await unit.students.revoke_invitation(card.id)

    async def get_active(
        self, unit: StudentsTransaction, token: str
    ) -> tuple[StudentCard, Invitation]:
        card, invitation = await load_active_invitation(
            unit.students, unit.students, self.tokens, self.clock, token
        )

        if await unit.students.find_connection(card.id) is not None:
            raise StudentError("invitation_invalid")

        return card, invitation

    async def preview(self, token: str, ip: str) -> InvitationPreview:
        await self.requests.access(ip)

        async with self.persistence.transaction() as unit:
            card, invitation = await self.get_active(unit, token)
            teacher = await unit.accounts.profile(card.teacher_id)

            if teacher is None:
                raise StudentError("invitation_invalid")

            return InvitationPreview(
                card.teacher_id, teacher.display_name, invitation.welcome, invitation.expires_at
            )
