"""Локальный сервер Playwright с отдельной БД и тестовым приёмником кодов."""

import asyncio
import os
import secrets

import uvicorn
from fastapi import HTTPException

from tests.postgres_testkit import migrated_schema, postgres_cluster
from tutorflow.bootstrap import build_services
from tutorflow.main import create_app
from tutorflow.modules.identity.domain import Contact, ContactKind


class Inbox:
    def __init__(self):
        self.messages: dict[str, str] = {}

    async def send(self, contact: Contact, code: str) -> None:
        self.messages[f"{contact.kind}:{contact.value}"] = code


async def main():
    port = int(os.environ.get("TUTORFLOW_E2E_API_PORT", "8865"))

    if not 1024 <= port <= 65535:
        raise ValueError("Недопустимый порт E2E API")

    inbox = Inbox()

    async with postgres_cluster() as cluster, migrated_schema(cluster) as database:
        services = await build_services(
            database, secrets.token_bytes(32), inbox, secure_cookie=False
        )
        app = create_app(services)


        @app.get("/__e2e/code", include_in_schema=False)
        async def test_code(kind: ContactKind, contact: str) -> dict[str, str]:
            code = inbox.messages.get(f"{kind}:{contact}")

            if not code:
                raise HTTPException(404)

            return {"code": code}


        try:
            await uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port)).serve()
        finally:
            await services.close_workers()


if __name__ == "__main__":
    asyncio.run(main())
