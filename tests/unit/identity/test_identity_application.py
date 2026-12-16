"""Проверяет сценарий Identity через порты без HTTP и PostgreSQL."""

from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

import pytest

from tutorflow.modules.identity.domain import (
    Account,
    Contact,
    ContactInput,
    ContactKind,
    IdentityError,
    IdentityPolicy,
    Registration,
    RegistrationDelivery,
    Role,
)
from tutorflow.modules.identity.registration import RegistrationService
from tutorflow.modules.identity.security import IdentitySecurity, ValidatedContacts
from tutorflow.modules.identity.service import (
    CodeDelivery,
    IdentityStore,
    Passwords,
    RateLimitService,
    SessionService,
)


class MemoryUnitOfWork:
    def __init__(self):
        self.repository = Mock(spec=IdentityStore)
        self.repository.find_registration_for_update.return_value = None
        self.active_transactions = 0

    @asynccontextmanager
    async def transaction(self):
        self.active_transactions += 1

        try:
            yield self.repository
        finally:
            self.active_transactions -= 1


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_075
async def test_registration_selects_role_and_consumes_locked_challenge():
    now = datetime(2026, 11, 24, 8, tzinfo=UTC)
    storage = MemoryUnitOfWork()
    repo = storage.repository
    repo.consume_rate_window.return_value = True
    repo.find_account_by_contact.return_value = None
    repo.save_registration.side_effect = lambda registration, *args, **kwargs: registration.id
    repo.add_account.return_value = True
    passwords = Mock(spec=Passwords)
    passwords.needs_rehash.return_value = False


    async def hash_outside_transaction(password):
        assert storage.active_transactions == 0

        return "test-digest"


    passwords.hash.side_effect = hash_outside_transaction
    delivery = Mock(spec=CodeDelivery)
    security = IdentitySecurity(b"test" * 8)
    policy = IdentityPolicy()
    sessions = SessionService(storage.transaction, security, policy, lambda: now)
    service = RegistrationService(
        storage.transaction,
        passwords,
        delivery,
        security,
        sessions,
        RateLimitService(storage.transaction, security),
        policy,
        lambda: now,
        contacts=ValidatedContacts(),
    )
    contact = Contact(ContactKind.EMAIL, "teacher@example.com")
    challenge_id = await service.start(ContactInput(contact.kind, contact.value), "127.0.0.1")
    repo.claim_registration_delivery.return_value = RegistrationDelivery(challenge_id, contact, 1)

    assert await service.deliver_pending(challenge_id)
    delivery.send.assert_called_once()

    delivered_contact, code = delivery.send.call_args.args

    assert delivered_contact == contact

    registration = repo.save_registration.call_args.args[0]
    repo.find_registration_for_update.return_value = registration
    result = await service.complete(challenge_id, code, "example password", "127.0.0.1", None)

    assert result.account.roles == frozenset({Role.TEACHER})
    assert result.account.contact == contact
    assert result.account.verified_at == now
    assert registration.code_digest != code
    repo.remove_registration.assert_called_once_with(challenge_id)
    assert repo.add_session.call_args.args[0].account_id == result.account.id


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_001
async def test_confirmation_checks_expiry_after_waiting_for_the_lock():
    from datetime import timedelta
    from uuid import uuid4

    from tutorflow.modules.identity.domain import IdentityError, Registration


    now = datetime(2026, 11, 24, 8, tzinfo=UTC)
    challenge_id = uuid4()
    contact = Contact(ContactKind.EMAIL, "teacher@example.com")
    security = IdentitySecurity(b"test" * 8)
    storage = MemoryUnitOfWork()
    repository = storage.repository
    repository.consume_rate_window.return_value = True
    repository.find_registration_for_update.return_value = Registration(
        challenge_id,
        contact,
        security.registration_digest(challenge_id, "12345678"),
        now,
        now + timedelta(seconds=1),
        5,
    )
    clock = iter((now, now + timedelta(seconds=2))).__next__
    policy = IdentityPolicy()
    service = RegistrationService(
        storage.transaction,
        Mock(spec=Passwords),
        Mock(spec=CodeDelivery),
        security,
        SessionService(storage.transaction, security, policy, clock),
        RateLimitService(storage.transaction, security),
        policy,
        clock,
        contacts=ValidatedContacts(),
    )

    with pytest.raises(IdentityError, match="challenge_invalid"):
        await service.complete(challenge_id, "12345678", "example password", "127.0.0.1", None)

    repository.add_account.assert_not_awaited()
    repository.add_session.assert_not_awaited()
    repository.update_password_hash.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_001
@pytest.mark.parametrize("rehash", [False, True])
async def test_login_rechecks_credentials_after_password_verification(rehash):
    from dataclasses import replace
    from uuid import uuid4

    from tutorflow.modules.identity.domain import Account, IdentityError
    from tutorflow.modules.identity.service import AuthenticationService


    now = datetime(2026, 11, 24, 8, tzinfo=UTC)
    contact = Contact(ContactKind.EMAIL, "teacher@example.com")
    account = Account(uuid4(), contact, frozenset({Role.TEACHER}), "old-hash", now)
    storage = MemoryUnitOfWork()
    repository = storage.repository
    repository.consume_rate_window.return_value = True
    repository.find_account_by_contact.side_effect = [
        account,
        replace(account, password_hash="changed-hash"),
    ]
    repository.find_account_for_update.return_value = replace(account, password_hash="changed-hash")
    passwords = Mock(spec=Passwords)
    passwords.needs_rehash.return_value = rehash
    security = IdentitySecurity(b"test" * 8)
    policy = IdentityPolicy()


    async def verify_outside_transaction(digest, password):
        assert storage.active_transactions == 0

        return digest == "old-hash"


    async def rehash_outside_transaction(password):
        assert storage.active_transactions == 0

        return "replacement-hash"


    passwords.hash.side_effect = rehash_outside_transaction
    passwords.verify.side_effect = verify_outside_transaction
    service = AuthenticationService(
        storage.transaction,
        passwords,
        SessionService(storage.transaction, security, policy, lambda: now),
        RateLimitService(storage.transaction, security),
        policy,
        lambda: now,
        "dummy-hash",
        contacts=ValidatedContacts(),
    )

    with pytest.raises(IdentityError, match="invalid_credentials"):
        await service.login(
            ContactInput(contact.kind, contact.value), "example password", "127.0.0.1", None
        )

    repository.add_session.assert_not_awaited()
    repository.update_password_hash.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_001
@pytest.mark.parametrize("password", ["short", "x" * 129])
async def test_registration_rejects_password_outside_policy_before_hashing(password):
    from uuid import uuid4

    from tutorflow.modules.identity.domain import IdentityError


    now = datetime(2026, 11, 24, 8, tzinfo=UTC)
    storage = MemoryUnitOfWork()
    passwords = Mock(spec=Passwords)
    passwords.needs_rehash.return_value = False
    security = IdentitySecurity(b"test" * 8)
    policy = IdentityPolicy()
    service = RegistrationService(
        storage.transaction,
        passwords,
        Mock(spec=CodeDelivery),
        security,
        SessionService(storage.transaction, security, policy, lambda: now),
        RateLimitService(storage.transaction, security),
        policy,
        lambda: now,
        contacts=ValidatedContacts(),
    )

    with pytest.raises(IdentityError, match="invalid_password"):
        await service.complete(uuid4(), "12345678", password, "127.0.0.1", None)

    passwords.hash.assert_not_awaited()
    storage.repository.add_account.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_001
async def test_registration_normalizes_contact_before_rate_limits_and_storage():
    now = datetime(2026, 11, 24, 8, tzinfo=UTC)
    storage = MemoryUnitOfWork()
    storage.repository.find_account_by_contact.return_value = None
    storage.repository.consume_rate_window.return_value = True
    storage.repository.save_registration.side_effect = lambda registration, *args, **kwargs: (
        registration.id
    )
    security = IdentitySecurity(b"test" * 8)
    policy = IdentityPolicy()
    service = RegistrationService(
        storage.transaction,
        Mock(spec=Passwords),
        Mock(spec=CodeDelivery),
        security,
        SessionService(storage.transaction, security, policy, lambda: now),
        RateLimitService(storage.transaction, security),
        policy,
        lambda: now,
        contacts=ValidatedContacts(),
    )

    await service.start(ContactInput(ContactKind.EMAIL, "  Teacher@EXAMPLE.COM  "), "127.0.0.1")

    expected = Contact(ContactKind.EMAIL, "teacher@example.com")

    storage.repository.find_account_by_contact.assert_awaited_once_with(expected)
    assert storage.repository.save_registration.call_args.args[0].contact == expected
    assert storage.repository.consume_rate_window.call_args_list[1].args[0] == security.digest(
        "rate", "register-contact", "email:teacher@example.com"
    )


@pytest.fixture
def identity_case():
    from types import SimpleNamespace

    from tutorflow.modules.identity.service import AuthenticationService


    now = datetime(2026, 11, 24, 8, tzinfo=UTC)
    storage = MemoryUnitOfWork()
    storage.repository.consume_rate_window.return_value = True
    storage.repository.find_account_by_contact.return_value = None
    passwords = Mock(spec=Passwords)
    passwords.needs_rehash.return_value = False
    passwords.verify.return_value = False
    security = IdentitySecurity(b"test" * 8)
    policy = IdentityPolicy()
    service = AuthenticationService(
        storage.transaction,
        passwords,
        SessionService(storage.transaction, security, policy, lambda: now),
        RateLimitService(storage.transaction, security),
        policy,
        lambda: now,
        "dummy-hash",
        contacts=ValidatedContacts(),
    )

    registration = RegistrationService(
        storage.transaction,
        passwords,
        Mock(spec=CodeDelivery),
        security,
        SessionService(storage.transaction, security, policy, lambda: now),
        RateLimitService(storage.transaction, security),
        policy,
        lambda: now,
        contacts=ValidatedContacts(),
    )

    return SimpleNamespace(
        authentication=service,
        registration=registration,
        passwords=passwords,
        repository=storage.repository,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_001
async def test_login_normalizes_contact_and_accepts_legacy_short_password(identity_case):
    from tutorflow.modules.identity.domain import IdentityError


    with pytest.raises(IdentityError, match="invalid_credentials"):
        await identity_case.authentication.login(
            ContactInput(ContactKind.EMAIL, " Teacher@EXAMPLE.COM "), "short", "127.0.0.1", None
        )

    identity_case.repository.find_account_by_contact.assert_awaited_once_with(
        Contact(ContactKind.EMAIL, "teacher@example.com")
    )
    identity_case.passwords.verify.assert_awaited_once_with("dummy-hash", "short")


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_001
@pytest.mark.parametrize("password", ["", "x" * 129])
async def test_login_rejects_invalid_password_size_before_hashing(identity_case, password):
    from tutorflow.modules.identity.domain import IdentityError


    with pytest.raises(IdentityError, match="invalid_password"):
        await identity_case.authentication.login(
            ContactInput(ContactKind.EMAIL, "teacher@example.com"), password, "127.0.0.1", None
        )

    identity_case.passwords.verify.assert_not_awaited()
    identity_case.repository.find_account_by_contact.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_001
@pytest.mark.parametrize(
    "contact",
    [
        ContactInput(ContactKind.EMAIL, "not-an-email"),
        ContactInput(ContactKind.EMAIL, "teacher@example.com\nBcc: other@example.com"),
        ContactInput(ContactKind.PHONE, "+١٥٥٥١٢٣٤٥٦٧"),
        ContactInput(ContactKind.PHONE, "15551234567"),
        ContactInput(ContactKind.EMAIL, "x" * 255),
    ],
)
@pytest.mark.parametrize("operation", ["registration", "login"])
async def test_scenarios_reject_invalid_contact_before_hashing_or_storage(
    identity_case, contact, operation
):
    from tutorflow.modules.identity.domain import IdentityError


    with pytest.raises(IdentityError, match="invalid_contact"):
        if operation == "registration":
            await identity_case.registration.start(contact, "127.0.0.1")
        else:
            await identity_case.authentication.login(contact, "example password", "127.0.0.1", None)

    identity_case.passwords.verify.assert_not_awaited()
    identity_case.repository.find_account_by_contact.assert_not_awaited()
    identity_case.repository.consume_rate_window.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.br_001
@pytest.mark.parametrize("code", ["", "123456789", "１２３４５６７８", "abcdefgh"])
async def test_registration_rejects_malformed_codes_before_hashing_or_storage(identity_case, code):
    from uuid import uuid4

    from tutorflow.modules.identity.domain import IdentityError


    with pytest.raises(IdentityError, match="challenge_invalid"):
        await identity_case.registration.complete(
            uuid4(), code, "example password", "127.0.0.1", None
        )

    identity_case.passwords.hash.assert_not_awaited()
    identity_case.repository.find_registration_for_update.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.parametrize("known", [False, True])
async def test_password_reset_request_only_delivers_to_an_existing_contact(identity_case, known):
    service = identity_case.registration
    repository = identity_case.repository
    contact = Contact(ContactKind.EMAIL, "teacher@example.com")
    account = Account(uuid4(), contact, frozenset({Role.TEACHER}), "old-hash", service.clock())
    repository.find_account_id_by_contact.return_value = account.id if known else None
    repository.save_registration.side_effect = lambda value, *args, **kwargs: value.id

    challenge_id = await service.start_password_reset(
        ContactInput(contact.kind, contact.value), "127.0.0.1"
    )

    stored = repository.save_registration.call_args.args[0]

    assert stored.id == challenge_id
    assert stored.password_reset
    assert stored.reset_account_id == (account.id if known else None)
    assert repository.save_registration.call_args.kwargs["delivery_enabled"] is known


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_password_reset_consumes_only_its_own_code_and_revokes_sessions(identity_case):
    service = identity_case.registration
    repository = identity_case.repository
    contact = Contact(ContactKind.EMAIL, "teacher@example.com")
    now = service.clock()
    account = Account(uuid4(), contact, frozenset({Role.STUDENT, Role.ADULT}), "old-hash", now)
    challenge_id = uuid4()
    code = service.security.registration_code(challenge_id)
    challenge = Registration(
        challenge_id,
        contact,
        service.security.registration_digest(challenge_id, code),
        now,
        now + service.policy.code_lifetime,
        5,
    )
    repository.find_registration_for_update.return_value = challenge

    with pytest.raises(IdentityError, match="challenge_invalid"):
        await service.complete_password_reset(
            challenge_id, code, "a new secure password", "127.0.0.1"
        )

    identity_case.passwords.hash.assert_not_awaited()

    repository.find_registration_for_update.return_value = replace(challenge, password_reset=True)

    with pytest.raises(IdentityError, match="challenge_invalid"):
        await service.complete_password_reset(
            challenge_id, code, "a new secure password", "127.0.0.1"
        )

    assert repository.save_attempts.call_args.args[0].remaining_attempts == 4

    repository.find_registration_for_update.return_value = replace(
        challenge, password_reset=True, reset_account_id=account.id
    )
    repository.find_account_for_update.return_value = account
    identity_case.passwords.hash.return_value = "new-hash"

    with pytest.raises(IdentityError, match="challenge_invalid"):
        await service.complete(challenge_id, code, "a new secure password", "127.0.0.1", None)

    repository.update_password_hash.assert_not_awaited()

    await service.complete_password_reset(challenge_id, code, "a new secure password", "127.0.0.1")
    repository.update_password_hash.assert_awaited_once_with(account.id, "new-hash")
    repository.remove_account_sessions.assert_awaited_once_with(account.id)
    repository.remove_registration.assert_awaited_once_with(challenge_id)
    repository.add_session.assert_not_awaited()
