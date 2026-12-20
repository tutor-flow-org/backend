"""Долги по сохранённой цене урока и отдельные датированные поступления."""

from asyncio import gather
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from tests.identity_testkit import IDENTITY_SECRET
from tests.integration.scheduling.test_lessons_api import BASE, create_lesson, lesson_body
from tests.students_testkit import card, client_for, teacher
from tutorflow.bootstrap import build_services


@pytest.mark.anyio
async def test_partial_payments_remain_across_months_and_replays_do_not_double_book(
    database, inbox
):
    clock = [datetime(2027, 1, 31, 10, tzinfo=UTC)]
    services = await build_services(
        database, IDENTITY_SECRET, inbox, secure_cookie=True, lesson_clock=lambda: clock[0]
    )
    queue = f"{BASE}/lesson-receivables"
    history = f"{BASE}/lesson-payment-history"

    async with client_for(services) as client, client_for(services) as stranger:
        headers = await teacher(client, inbox, "payments-owner@example.com")
        other_headers = await teacher(stranger, inbox, "payments-stranger@example.com")
        present, absent, other, free = [await card(client, headers) for _ in range(4)]
        tomorrow = clock[0] + timedelta(hours=2)
        lesson = await create_lesson(
            client,
            headers,
            lesson_body(
                starts_at=tomorrow.isoformat(),
                title="Алгебра",
                participants=[
                    {"card_id": item["id"], "price": {"amount": amount}}
                    for item, amount in (
                        (present, "1200"),
                        (absent, "900"),
                        (other, "200"),
                        (free, "0"),
                    )
                ],
            ),
        )
        path = f"{BASE}/lessons/{lesson['id']}"
        first = f"{path}/payments/{present['id']}/entries/{uuid4()}"
        second = f"{path}/payments/{present['id']}/entries/{uuid4()}"
        payment = {"amount": "500", "received_on": "2027-01-31"}
        before = await client.put(first, json=payment, headers=headers)

        assert before.status_code == 409 and before.json()["code"] == "lesson_not_chargeable"
        assert (await client.get(f"{queue}/count")).json() == {"count": 0}

        clock[0] += timedelta(hours=3)
        result = await client.post(
            f"{path}/completion",
            json={
                "expected_version": 1,
                "outcome": "held",
                "attendance": [
                    {"card_id": present["id"], "attendance": "present"},
                    {"card_id": absent["id"], "attendance": "absent"},
                ],
            },
            headers=headers,
        )

        assert result.status_code == 200, result.text

        outstanding = (await client.get(queue)).json()["items"]

        assert {row["card_id"]: row["balance"] for row in outstanding} == {
            present["id"]: "1200.00",
            other["id"]: "200.00",
        }
        assert (await client.get(f"{queue}/count")).json() == {"count": 1}

        page = (await client.get(queue, params={"limit": 1})).json()
        cursor = page["next_after"]
        remaining = (
            await client.get(
                queue,
                params={
                    "limit": 1,
                    "after_start": cursor["starts_at"],
                    "after_lesson_id": cursor["lesson_id"],
                    "after_card_id": cursor["card_id"],
                },
            )
        ).json()

        assert remaining["items"][0]["card_id"] != page["items"][0]["card_id"]
        assert remaining["next_after"] is None

        absent_entry = f"{path}/payments/{absent['id']}/entries/{uuid4()}"

        assert (await client.put(absent_entry, json=payment, headers=headers)).status_code == 409
        assert (await stranger.put(first, json=payment, headers=other_headers)).status_code == 404

        receipts = await gather(
            *(client.put(first, json=payment, headers=headers) for _ in range(2))
        )

        assert [response.status_code for response in receipts] == [200, 200]
        assert receipts[0].json() == receipts[1].json()
        assert len((await client.get(f"{path}/payments")).json()["items"]) == 1

        january = {"from": "2027-01-01", "to": "2027-02-01"}
        february = {"from": "2027-02-01", "to": "2027-03-01"}

        assert (await client.get(history, params=january)).json()["items"][0]["received"][
            "amount"
        ] == "500.00"
        assert (await client.get(history, params=february)).json()["items"] == []

        balances = (await client.get(f"{path}/balances")).json()

        assert (
            next(row for row in balances if row["card_id"] == present["id"])["balance"] == "700.00"
        )

        changed = await client.put(
            first, json=payment | {"amount": "550", "expected_revision": 1}, headers=headers
        )

        assert changed.status_code == 200 and changed.json()["revision"] == 2

        stale = await client.put(first, json=payment | {"expected_revision": 1}, headers=headers)

        assert stale.status_code == 409

        paid = await client.put(
            second, json={"amount": "650", "received_on": "2027-02-01"}, headers=headers
        )

        assert paid.status_code == 200

        other_payment = f"{path}/payments/{other['id']}/entries/{uuid4()}"

        assert (
            await client.put(
                other_payment, json={"amount": "200", "received_on": "2027-02-01"}, headers=headers
            )
        ).status_code == 200
        assert (await client.get(queue)).json()["items"] == []
        assert (await client.get(f"{queue}/count")).json() == {"count": 0}
        assert len((await client.get(history, params=february)).json()["items"]) == 2

        removed = await client.delete(second, params={"expected_revision": 1}, headers=headers)

        assert removed.status_code == 204

        replay = await client.put(
            second, json={"amount": "650", "received_on": "2027-02-01"}, headers=headers
        )

        assert replay.status_code == 409
        assert (await client.get(queue)).json()["items"][0]["balance"] == "650.00"

        corrected = await client.post(
            f"{path}/completion",
            json={
                "expected_version": 2,
                "outcome": "not_held",
                "attendance": [{"card_id": present["id"], "attendance": "absent"}],
            },
            headers=headers,
        )

        assert corrected.status_code == 200, corrected.text
        assert (await client.get(queue)).json()["items"] == []
        assert (await client.get(history, params=january)).json()["items"][0]["received"][
            "amount"
        ] == "550.00"


@pytest.mark.anyio
@pytest.mark.br_061
async def test_completion_and_receipts_are_atomic_and_months_are_private(database, inbox):
    clock = [datetime(2027, 1, 31, 10, tzinfo=UTC)]
    services = await build_services(
        database, IDENTITY_SECRET, inbox, secure_cookie=True, lesson_clock=lambda: clock[0]
    )
    report = f"{BASE}/lesson-payment-months"

    async with client_for(services) as client, client_for(services) as stranger:
        headers = await teacher(client, inbox, "income-owner@example.com")

        await teacher(stranger, inbox, "income-other@example.com")

        people = [await card(client, headers) for _ in range(2)]
        lesson = await create_lesson(
            client,
            headers,
            lesson_body(
                starts_at=(clock[0] + timedelta(hours=1)).isoformat(),
                participants=[
                    {"card_id": item["id"], "price": {"amount": "1000"}} for item in people
                ],
            ),
        )
        clock[0] += timedelta(days=1)
        path = f"{BASE}/lessons/{lesson['id']}"
        payments = [
            {"card_id": person["id"], "amount": "500.25", "received_on": "2027-02-01"}
            for person in people
        ]
        body = {"outcome": "held", "expected_version": 1, "payments": payments}

        for bad in (
            [payments[0], payments[0]],
            [payments[0] | {"received_on": "2027-02-02"}],
            [payments[0] | {"amount": "1000.01"}],
        ):
            response = await client.post(
                f"{path}/completion", json=body | {"payments": bad}, headers=headers
            )

            assert response.status_code == 422

        invalid = body | {"attendance": [{"card_id": people[1]["id"], "attendance": "absent"}]}

        assert (
            await client.post(f"{path}/completion", json=invalid, headers=headers)
        ).status_code == 409
        assert (await client.get(report)).json() == []

        saved = await client.post(f"{path}/completion", json=body, headers=headers)

        assert saved.status_code == 200, saved.text
        assert (
            await client.post(f"{path}/completion", json=body, headers=headers)
        ).status_code == 409
        assert (await stranger.get(report)).json() == []
        assert (await client.get(report)).json() == [
            {"month": "2027-01", "received": "0.00", "lessons": 1, "payments": 0},
            {"month": "2027-02", "received": "1000.50", "lessons": 0, "payments": 2},
        ]

        first = (await client.get(f"{path}/payments")).json()["items"][0]
        entry = f"{path}/payments/{first['card_id']}/entries"
        stale = {"amount": "499.75", "expected_balance": "1000", "received_on": "2027-02-01"}

        assert (
            await client.put(f"{entry}/{uuid4()}", json=stale, headers=headers)
        ).status_code == 409
        assert (
            await client.delete(
                f"{entry}/{first['id']}", params={"expected_revision": 1}, headers=headers
            )
        ).status_code == 204
        assert (await client.get(report)).json()[1]["received"] == "500.25"

        # Две вкладки одновременно закрывают один и тот же остаток разными идентификаторами.
        final = stale | {"amount": "1000", "expected_balance": "1000"}
        responses = await gather(
            *(client.put(f"{entry}/{uuid4()}", json=final, headers=headers) for _ in range(2))
        )

        assert sorted(response.status_code for response in responses) == [200, 409]
        assert (await client.get(report)).json()[1]["received"] == "1500.25"
