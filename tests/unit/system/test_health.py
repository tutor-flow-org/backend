"""Проверка доступности HTTP-процесса."""

import asyncio

from httpx import ASGITransport, AsyncClient

from tutorflow.main import app


def test_health_returns_service_status():
    async def request_health():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.get("/health")


    response = asyncio.run(request_health())

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_lifespan_releases_only_owned_services():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from tutorflow.main import application_lifespan, create_app


    async def run():
        application = create_app()
        engine = SimpleNamespace(dispose=AsyncMock())
        services = SimpleNamespace(engine=engine)
        application.state.services = services

        async with application_lifespan(application):
            assert application.state.services is services

        engine.dispose.assert_awaited_once()
        assert application.state.services is None

        application.state.owns_services = False
        application.state.services = services

        async with application_lifespan(application):
            pass

        engine.dispose.assert_awaited_once()
        assert application.state.services is services


    asyncio.run(run())
