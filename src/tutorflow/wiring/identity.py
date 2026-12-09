"""Сборка сервисов аккаунта и общих механизмов регистрации."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from tutorflow.modules.identity.application.ports import CodeDelivery
from tutorflow.modules.identity.application.services.authentication import AuthenticationService
from tutorflow.modules.identity.application.services.profiles import ProfileService
from tutorflow.modules.identity.application.services.rate_limits import RateLimitService
from tutorflow.modules.identity.application.services.registration import RegistrationService
from tutorflow.modules.identity.application.services.roles import RoleService
from tutorflow.modules.identity.application.services.sessions import SessionService
from tutorflow.modules.identity.domain.policies import IdentityPolicy
from tutorflow.modules.identity.infrastructure.delivery.sender import (
    ObservedCodeDelivery,
)
from tutorflow.modules.identity.infrastructure.persistence.unit_of_work import (
    PostgresIdentityUnitOfWork,
)
from tutorflow.modules.identity.infrastructure.security.passwords import ArgonPasswords
from tutorflow.modules.identity.infrastructure.security.settings import PasswordHashingSettings
from tutorflow.modules.identity.infrastructure.security.tokens import IdentitySecurity
from tutorflow.modules.identity.infrastructure.validation.contacts import ValidatedContacts
from tutorflow.shared.infrastructure.metrics import Metrics


@dataclass(frozen=True)
class IdentityServices:
    registration: RegistrationService
    authentication: AuthenticationService
    sessions: SessionService
    profiles: ProfileService
    roles: RoleService


async def build_identity(
    engine: AsyncEngine,
    secret: bytes,
    delivery: CodeDelivery,
    metrics: Metrics,
    identity_policy: IdentityPolicy | None,
    password_hashing: PasswordHashingSettings | None,
    now_utc: Callable[[], datetime],
) -> tuple[IdentityServices, RateLimitService]:
    passwords = ArgonPasswords(password_hashing)
    dummy_hash = await passwords.hash(secrets.token_hex(32))

    policy = identity_policy or IdentityPolicy()
    persistence = PostgresIdentityUnitOfWork(engine)
    security = IdentitySecurity(secret)
    contacts = ValidatedContacts()
    rate_limits = RateLimitService(persistence, security)
    sessions = SessionService(persistence, security, policy, now_utc)
    registration = RegistrationService(
        persistence,
        passwords,
        ObservedCodeDelivery(delivery, metrics),
        security,
        sessions,
        rate_limits,
        policy,
        now_utc,
        contacts=contacts,
    )
    authentication = AuthenticationService(
        persistence,
        passwords,
        sessions,
        rate_limits,
        policy,
        now_utc,
        dummy_hash,
        contacts=contacts,
    )

    return IdentityServices(
        registration,
        authentication,
        sessions,
        ProfileService(persistence),
        RoleService(persistence, now_utc),
    ), rate_limits
