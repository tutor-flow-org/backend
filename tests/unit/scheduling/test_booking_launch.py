"""В стартовой конфигурации запись закрыта до обращения к услугам расписания."""

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from tutorflow.main import create_app


@pytest.mark.anyio
async def test_booking_endpoints_closed_by_default(monkeypatch):
    monkeypatch.delenv("TUTORFLOW_HTTP_SELF_BOOKING_ENABLED", raising=False)

    app = create_app()
    key = uuid4()
    endpoints = [
        ("POST", "/availability"),
        ("GET", "/availability"),
        ("PUT", f"/availability/{key}"),
        ("DELETE", f"/availability/{key}"),
        ("GET", "/bookings"),
        ("POST", f"/bookings/{key}/decision"),
        ("POST", f"/lessons/{key}/time-options"),
        ("GET", f"/students/cards/{key}/availability"),
        ("GET", f"/students/cards/{key}/availability/matches"),
    ]

    for role in ("teachers", "students"):
        own = f"/me/{role}/{key}"

        endpoints.extend(
            [
                ("GET", f"{own}/available-slots"),
                ("GET", f"{own}/bookings"),
                ("POST", f"{own}/bookings"),
                ("POST", f"{own}/bookings/{key}/withdraw"),
                ("GET", f"{own}/availability"),
                ("PUT", f"{own}/availability"),
            ]
        )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://test/api/v1/"
    ) as client:
        for method, path in endpoints:
            response = await client.request(method, path)

            assert response.status_code == 404, (method, path, response.text)
            assert response.json()["code"] == "not_found"

        assert (await client.get("/lessons")).status_code == 401
        assert app.state.services is None
