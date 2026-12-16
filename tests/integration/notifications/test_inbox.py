"""Уведомления по совершённым командам с правами кабинета ребёнка и взрослого."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.integration.identity.test_child_accounts_api import child_login
from tests.integration.scheduling.test_lessons_api import BASE, create_lesson, lesson_body
from tests.students_testkit import adult_invitation, card, client_for, register_adult, teacher


@pytest.mark.anyio
async def test_lesson_reminder_follows_current_start_and_cancelled_lesson_does_not_remind(
    client, inbox, services
):
    headers = await teacher(client, inbox, "notice-teacher@example.com")
    recipient = await card(client, headers)
    card_id = recipient["id"]
    adult_token = (await adult_invitation(client, headers, card_id))["token"]
    endpoint = f"{BASE}/me/notifications"

    async with (
        client_for(services) as adult,
        client_for(services) as child,
        client_for(services) as outsider,
    ):
        adult_headers = await register_adult(adult, inbox, adult_token, "notice-adult@example.com")
        created = await adult.post(
            f"{BASE}/me/students/{card_id}/child-account", headers=adult_headers
        )

        assert created.status_code == 201, created.text
        await child_login(child, created.json())

        outsider_headers = await teacher(outsider, inbox, "notice-outsider@example.com")
        other_card = await card(outsider, outsider_headers)
        now = datetime.now(UTC)

        await create_lesson(
            outsider,
            outsider_headers,
            lesson_body(
                [other_card["id"]],
                starts_at=(now + timedelta(hours=2)).isoformat(),
                title="Чужой урок",
            ),
        )

        lesson = await create_lesson(
            client,
            headers,
            lesson_body(
                [card_id], starts_at=(now + timedelta(hours=2)).isoformat(), title="Свой урок"
            ),
        )
        lesson_path = f"{BASE}/lessons/{lesson['id']}"
        reminder_id = f"lesson-reminder:{lesson['id']}"
        child_url, adult_url = f"{endpoint}?role=student", f"{endpoint}?role=adult"

        response = await child.get(child_url)

        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        assert [(row["id"], row["title"]) for row in response.json()] == [
            (reminder_id, "Свой урок")
        ]
        assert (await child.get(adult_url)).status_code == 403

        new_start = now + timedelta(hours=4)
        moved = await client.patch(
            lesson_path,
            json={"starts_at": new_start.isoformat(), "expected_version": 1},
            headers=headers,
        )

        assert moved.status_code == 200, moved.text

        child_items = (await child.get(child_url)).json()

        assert {row["kind"] for row in child_items} == {"lesson_rescheduled", "lesson_reminder"}
        assert len({row["id"] for row in child_items}) == 2
        assert all(datetime.fromisoformat(row["starts_at"]) == new_start for row in child_items)
        assert (await child.get(child_url)).json() == child_items
        assert (await adult.get(adult_url)).json() == child_items
        assert len((await client.get(f"{endpoint}?role=teacher")).json()) == 2

        cancelled = await client.post(
            f"{lesson_path}/cancellation",
            json={"expected_version": 2, "cancelled": True},
            headers=headers,
        )

        assert cancelled.status_code == 200, cancelled.text
        assert {row["kind"] for row in (await child.get(child_url)).json()} == {
            "lesson_cancelled",
            "lesson_rescheduled",
        }

        disconnected = await adult.delete(
            f"{BASE}/me/students/{card_id}/connection", headers=adult_headers
        )

        assert disconnected.status_code == 204
        assert (await adult.get(adult_url)).json() == []
