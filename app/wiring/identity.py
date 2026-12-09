"""Сборка сервисов аккаунта и общих механизмов регистрации."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.identity.application.ports import CodeDelivery
from app.modules.identity.application.services.authentication import AuthenticationService
from app.modules.identity.application.services.profiles import ProfileService
from app.modules.identity.application.services.rate_limits import RateLimitService
from app.modules.identity.application.services.registration import RegistrationService
from app.modules.identity.application.services.roles import RoleService
from app.modules.identity.application.services.sessions import SessionService
from app.modules.identity.domain.policies import IdentityPolicy
from app.modules.identity.infrastructure.delivery.sender import (
    ObservedCodeDelivery,
)
from app.modules.identity.infrastructure.persistence.unit_of_work import PostgresIdentityUnitOfWork
from app.modules.identity.infrastructure.security.passwords import ArgonPasswords
from app.modules.identity.infrastructure.security.settings import PasswordHashingSettings
from app.modules.identity.infrastructure.security.tokens import IdentitySecurity
from app.modules.identity.infrastructure.validation.contacts import ValidatedContacts
from app.shared.infrastructure.metrics import Metrics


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
