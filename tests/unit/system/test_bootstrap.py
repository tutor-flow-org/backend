"""Проверка владения ресурсами при отмене сборки сервисов."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.identity_testkit import IDENTITY_SECRET, Inbox
from tutorflow import bootstrap
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.identity.domain import IdentityError


def test_cancelled_build_closes_partial_workers_without_disposing_external_engine(monkeypatch):
    async def run():
        entered = asyncio.Event()
        passwords = bootstrap.ArgonPasswords()
        validator = bootstrap.SafeFileValidator()
        engine = bootstrap.postgres_engine("postgresql+psycopg://localhost/test")
        dispose = AsyncMock()

        monkeypatch.setattr(AsyncEngine, "dispose", dispose)


        async def blocked_identity(*args):
            entered.set()
            await asyncio.Event().wait()


        monkeypatch.setattr(bootstrap, "ArgonPasswords", lambda settings: passwords)
        monkeypatch.setattr(bootstrap, "SafeFileValidator", lambda: validator)
        monkeypatch.setattr(bootstrap, "build_identity", blocked_identity)

        task = asyncio.create_task(
            bootstrap.build_services(engine, IDENTITY_SECRET, Inbox(), secure_cookie=True)
        )

        await entered.wait()
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        with pytest.raises(IdentityError, match="identity_busy"):
            await passwords.hash("password")

        with pytest.raises(AssignmentError, match="assignment_busy"):
            await validator.validate("file.txt", "text/plain", b"test")

        dispose.assert_not_awaited()


    asyncio.run(run())
