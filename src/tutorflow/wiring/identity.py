"""Сборка сервисов аккаунта и общих механизмов регистрации."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncEngine

from tutorflow.modules.identity.delivery import ObservedCodeDelivery
from tutorflow.modules.identity.domain import IdentityPolicy
from tutorflow.modules.identity.registration import RegistrationService
from tutorflow.modules.identity.repository import identity_transactions
from tutorflow.modules.identity.security import (
    ArgonPasswords,
    IdentitySecurity,
    PasswordHashingSettings,
    ValidatedContacts,
)
from tutorflow.modules.identity.service import (
    AuthenticationService,
    CodeDelivery,
    ProfileService,
    RateLimitService,
    RoleService,
    SessionService,
)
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
    transaction = identity_transactions(engine)
    security = IdentitySecurity(secret)
    contacts = ValidatedContacts()
    rate_limits = RateLimitService(transaction, security)
    sessions = SessionService(transaction, security, policy, now_utc)
    registration = RegistrationService(
        transaction,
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
        transaction,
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
        ProfileService(transaction),
        RoleService(transaction, now_utc),
    ), rate_limits
