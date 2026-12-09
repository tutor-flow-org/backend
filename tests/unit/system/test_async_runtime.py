"""Проверки асинхронных границ backend."""

import asyncio
import inspect
import time
from types import SimpleNamespace

from fastapi.routing import APIRoute

from tutorflow.main import create_app
from tutorflow.modules.identity.infrastructure.security.passwords import ArgonPasswords


def api_routes(router):
    for route in router.routes:
        if isinstance(route, APIRoute):
            yield route
        elif (included := getattr(route, "original_router", None)) is not None:
            yield from api_routes(included)


def test_io_routes_are_coroutines():
    application = create_app()
    routes = list(api_routes(application))
    schema = application.openapi()
    operations = sum(len(path) for path in schema["paths"].values())

    assert operations > 0
    assert (
        sum(len(route.methods or ()) for route in routes if route.include_in_schema) == operations
    )
    assert any(route.path.endswith("/auth/login") for route in routes)

    for route in routes:
        assert inspect.iscoroutinefunction(route.endpoint), route.path


def test_password_hashing_does_not_block_event_loop(monkeypatch):
    passwords = ArgonPasswords()
    events = []


    def slow_hash(value):
        time.sleep(0.05)
        events.append("hashed")

        return "digest"


    async def heartbeat():
        await asyncio.sleep(0.01)
        events.append("heartbeat")


    async def run():
        result, _ = await asyncio.gather(passwords.hash("password"), heartbeat())

        assert result == "digest"


    monkeypatch.setattr(passwords, "hasher", SimpleNamespace(hash=slow_hash))
    asyncio.run(run())
    assert events == ["heartbeat", "hashed"]
