"""Сборка карточек, приглашений и детских аккаунтов."""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from tutorflow.integrations.students import PostgresStudentsUnitOfWork, StudentRateLimits
from tutorflow.modules.identity import Role
from tutorflow.modules.identity.registration import RegistrationService
from tutorflow.modules.identity.service import RateLimitService
from tutorflow.modules.students.adults import AdultService
from tutorflow.modules.students.cards import CardService
from tutorflow.modules.students.children import ChildAccountService
from tutorflow.modules.students.domain import AdultAccessPolicy, StudentPolicy
from tutorflow.modules.students.invitations import InvitationService, InvitedRegistrationService
from tutorflow.modules.students.responsibilities import ResponsibilityService
from tutorflow.modules.students.security import SecureInvitationTokens
from tutorflow.modules.students.service import (
    AdultServices,
    StudentServices,
)
from tutorflow.modules.students.settings import StudentSettings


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
    student_services = StudentServices(
        ResponsibilityService(student_persistence, now_utc),
        CardService(student_persistence),
        invitation_service,
        InvitedRegistrationService(
            student_persistence, registration, invitation_service, Role.STUDENT
        ),
    )

    adult_invitations = AdultService(
        student_persistence,
        SecureInvitationTokens(secret, purpose=b"adults-invitation\0"),
        StudentRateLimits(rate_limits, student_policy, registration),
        student_policy,
        adult_policy,
        now_utc,
    )
    adult_services = AdultServices(
        adult_invitations,
        InvitedRegistrationService(
            student_persistence, registration, adult_invitations, Role.ADULT
        ),
    )

    return student_services, adult_services, ChildAccountService(student_persistence, now_utc)
