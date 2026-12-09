"""Сборка карточек, приглашений и детских аккаунтов."""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from app.integrations.students import PostgresStudentsUnitOfWork, StudentRateLimits
from app.modules.identity.application.services.rate_limits import RateLimitService
from app.modules.identity.application.services.registration import RegistrationService
from app.modules.identity.public import Role
from app.modules.students.application.services.adult_connections import AdultConnectionService
from app.modules.students.application.services.adult_invitations import AdultInvitationService
from app.modules.students.application.services.cards import CardService
from app.modules.students.application.services.child_accounts import ChildAccountService
from app.modules.students.application.services.collection import AdultServices, StudentServices
from app.modules.students.application.services.connections import ConnectionService
from app.modules.students.application.services.invitations import InvitationService
from app.modules.students.application.services.profiles import LearningProfileService
from app.modules.students.application.services.registration import InvitedRegistrationService
from app.modules.students.application.services.responsibilities import ResponsibilityService
from app.modules.students.domain.policies import AdultAccessPolicy, StudentPolicy
from app.modules.students.infrastructure.security.tokens import SecureInvitationTokens
from app.modules.students.infrastructure.settings import StudentSettings


def build_students(
    engine: AsyncEngine,
    secret: bytes,
    registration: RegistrationService,
    rate_limits: RateLimitService,
    student_policy: StudentPolicy | None,
    adult_policy: AdultAccessPolicy | None,
    now_utc: Callable[[], datetime],
) -> tuple[StudentServices, AdultServices, ChildAccountService]:
    student_settings = StudentSettings()
    student_policy = student_policy or student_settings.policy
    adult_policy = adult_policy or student_settings.adult_policy
    student_persistence = PostgresStudentsUnitOfWork(engine, registration)
    invitation_service = InvitationService(
        student_persistence,
        SecureInvitationTokens(secret),
        StudentRateLimits(rate_limits, student_policy, registration),
        student_policy,
        now_utc,
    )
    connection_service = ConnectionService(student_persistence, invitation_service)
    student_services = StudentServices(
        ResponsibilityService(student_persistence, now_utc),
        CardService(student_persistence),
        LearningProfileService(student_persistence),
        invitation_service,
        connection_service,
        InvitedRegistrationService(
            student_persistence, registration, invitation_service, connection_service, Role.STUDENT
        ),
    )

    adult_invitations = AdultInvitationService(
        student_persistence,
        SecureInvitationTokens(secret, purpose=b"adults-invitation\0"),
        StudentRateLimits(rate_limits, student_policy, registration),
        student_policy,
        adult_policy,
        now_utc,
    )
    adult_connections = AdultConnectionService(student_persistence, adult_invitations, adult_policy)
    adult_services = AdultServices(
        adult_invitations,
        adult_connections,
        InvitedRegistrationService(
            student_persistence, registration, adult_invitations, adult_connections, Role.ADULT
        ),
    )

    return student_services, adult_services, ChildAccountService(student_persistence, now_utc)
