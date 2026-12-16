"""Приглашения, подключения и регистрация ученика."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from tutorflow.modules.identity import Actor, InvitedRegistration, InvitedSession, Principal, Role

from .access import owned_card, require_page_size, require_student, require_teacher
from .contracts import (
    InvitationLookup,
    InvitationPreview,
    InvitationTokens,
    InvitedAccess,
    IssuedInvitation,
    StudentRequests,
    StudentsRepository,
    StudentsTransaction,
    StudentsUnitOfWork,
)
from .domain import (
    WELCOME_MAX_LENGTH,
    Connection,
    Invitation,
    StudentCard,
    StudentError,
    StudentPolicy,
    TeacherConnection,
    optional_text,
)
from .responsibilities import assign_initial_responsibility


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

    async def connect(
        self, unit: StudentsTransaction, card: StudentCard, invitation: Invitation, account_id: UUID
    ) -> Connection:
        if (
            card.teacher_id == account_id
            or await unit.adults.find_connection(card.id, account_id) is not None
        ):
            raise StudentError("self_connection_forbidden")

        if await unit.accounts.activate_role(account_id, Role.STUDENT) is None:
            raise StudentError("authentication_required")

        invitation.require_for(card, self.clock())

        if await unit.students.find_teacher_connection(card.teacher_id, account_id) is not None:
            raise StudentError("student_already_connected")

        if not await unit.students.consume_invitation(invitation.id, self.clock()):
            raise StudentError("invitation_invalid")

        connection = Connection(card.id, card.teacher_id, account_id)

        await unit.students.add_connection(connection)
        await assign_initial_responsibility(unit, card.id, account_id, self.clock())

        return connection

    async def accept(self, actor: Principal, token: str, ip: str) -> Connection:
        await self.requests.access(ip)

        async with self.persistence.transaction() as unit:
            card, invitation = await self.get_active(unit, token)

            return await self.connect(unit, card, invitation, actor.account_id)

    async def disconnect(self, actor: Actor, card_id: UUID) -> None:
        async with self.persistence.transaction() as unit:
            if actor.role is Role.TEACHER:
                card = await owned_card(unit.students, actor, card_id)
            else:
                require_student(actor)

                card = await unit.students.find_student_card(card_id, actor.account_id)

                if card is None:
                    raise StudentError("student_connection_not_found")

            connection = await unit.students.find_connection(card.id)

            if connection is None or (
                actor.role is not Role.TEACHER and connection.account_id != actor.account_id
            ):
                raise StudentError("student_connection_not_found")

            await unit.accounts.lock_profile(connection.account_id, Role.STUDENT)
            await unit.students.delete_connection(card.id)
            await unit.students.revoke_invitation(card.id)

    async def list(
        self, actor: Actor, after_id: UUID | None, limit: int
    ) -> list[TeacherConnection]:
        require_student(actor)
        require_page_size(limit)

        async with self.persistence.transaction() as unit:
            rows = await unit.students.list_connections(actor.account_id, after_id, limit + 1)
            teachers = await unit.accounts.profiles([row.teacher_id for row, _ in rows])
            responsible = await unit.students.scheduling_responsibilities(
                actor.account_id, [row.card_id for row, archived in rows if not archived]
            )

        return [
            TeacherConnection(
                row.card_id,
                row.teacher_id,
                teachers[row.teacher_id].display_name if row.teacher_id in teachers else None,
                archived,
                row.card_id in responsible,
            )
            for row, archived in rows
        ]


class InvitedRegistrationService:
    def __init__(
        self,
        persistence: StudentsUnitOfWork,
        identity: InvitedRegistration,
        access: InvitedAccess,
        role: Role,
    ) -> None:
        self.persistence = persistence
        self.identity = identity
        self.access = access
        self.role = role

    async def start(self, token: str, kind: str, contact: str, ip: str) -> UUID:
        await self.access.requests.access(ip)

        async with self.persistence.transaction() as unit:
            _, invitation = await self.access.get_active(unit, token)

        return await self.identity.start_invited(kind, contact, invitation.id, ip, role=self.role)

    async def complete(
        self,
        token: str,
        challenge_id: UUID,
        code: str,
        password: str,
        ip: str,
        previous_token: str | None,
    ) -> InvitedSession:
        await self.access.requests.access(ip)

        async with self.persistence.transaction() as unit:
            _, invitation = await self.access.get_active(unit, token)

        proof = await self.identity.prepare_invited(
            challenge_id, code, password, invitation.id, ip, role=self.role
        )

        async with self.persistence.transaction() as unit:
            card, current = await self.access.get_active(unit, token)

            if current.id != proof.invitation_id or proof.role is not self.role:
                raise StudentError("invitation_invalid")

            session = await unit.accounts.register(proof, previous_token)

            await self.access.connect(unit, card, current, session.account_id)

            return session

    async def deliver_pending(self, challenge_id: UUID) -> bool:
        return await self.identity.deliver_pending(challenge_id)
