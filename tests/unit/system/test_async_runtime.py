"""Проверки асинхронных границ backend."""

import asyncio
import inspect
import time
from types import SimpleNamespace

from fastapi.routing import APIRoute

from tutorflow.main import create_app
from tutorflow.modules.identity.security import ArgonPasswords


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


def test_worker_close_drains_cancelled_calls_and_rejects_waiting_admission():
    from threading import Event

    import pytest

    from tutorflow.runtime import BoundedWorker, WorkerBusy


    entered = Event()
    release = Event()


    def operation() -> str:
        entered.set()

        if not release.wait(5):
            raise RuntimeError("Тест не освободил поток")

        return "done"


    async def run():
        worker = BoundedWorker(1, 1)
        active = asyncio.create_task(worker.run(operation))

        try:
            assert await asyncio.to_thread(entered.wait, 1)
            active.cancel()

            with pytest.raises(asyncio.CancelledError):
                await active

            queued = asyncio.create_task(worker.run(lambda: "unexpected"))

            await asyncio.sleep(0)

            closing = asyncio.create_task(worker.aclose())

            await asyncio.sleep(0)

            assert not closing.done()

            with pytest.raises(WorkerBusy):
                await worker.run(lambda: "unexpected")
        finally:
            release.set()

        await closing

        with pytest.raises(WorkerBusy):
            await queued

        await worker.aclose()


    asyncio.run(run())
