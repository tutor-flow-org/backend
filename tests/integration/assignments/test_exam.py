"""Выдача из внешнего источника, изоляция и отсутствие импорта каталога."""

import pytest

from tests.integration.assignments.test_assigned_work import assign
from tests.integration.assignments.test_interactive_tests import create_test
from tests.students_testkit import card, teacher
from tutorflow.modules.assignments.application.exam import ExamPage, ExamQuestion
from tutorflow.modules.assignments.domain.exceptions import AssignmentError


pytestmark = pytest.mark.anyio
ENDPOINT = "/api/v1/assignment-exams/russian"


@pytest.mark.br_110
async def test_exam_protected_and_read_only(client, inbox, services, monkeypatch):
    calls = []


    async def source(number, page):
        calls.append((number, page))

        if page == 1:
            raise AssignmentError("exam_unavailable")

        return ExamPage((ExamQuestion("ABC123", "Вопрос"),), 1)


    monkeypatch.setattr(services.tests, "source", source)
    assert (await client.get(ENDPOINT + "?number=5")).status_code == 401

    headers = await teacher(client, inbox, "exam@example.com")

    for params in ("number=28", "number=0", "number=5&page=-1", "number=5&page=50"):
        assert (await client.get(ENDPOINT + "?" + params)).status_code == 422

    assert not calls

    response = await client.get(ENDPOINT + "?number=5")

    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    assert response.json() == {"items": [{"code": "ABC123", "text": "Вопрос"}], "next_page": 1}
    assert (await client.get(ENDPOINT + "?number=5&page=1")).status_code == 503
    assert calls == [(5, 0), (5, 1)]

    for path in ("assignment-questions", "assignment-tests"):
        assert not (await client.get("/api/v1/" + path)).json()["items"]

    first, second = await card(client, headers), await card(client, headers)
    test = await create_test(
        client,
        headers,
        title="ЕГЭ",
        items=[
            {
                "question": {
                    "text": "Условие",
                    "source": "ФИПИ ЕГЭ · ABC123",
                    "answer_type": "short",
                }
            },
            {"question": {"text": "Другое", "source": "Частная пометка"}},
        ],
    )

    await assign(client, headers, card_ids=[first["id"]], items=[{"test_id": test["id"]}])


    async def history(student):
        return (await client.get("/api/v1/works?card_id=" + student["id"])).json()["items"]


    assert (await history(first))[0]["progress"][0]["exam_codes"] == ["ABC123"]
    assert not await history(second)
