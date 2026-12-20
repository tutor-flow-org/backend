"""Индивидуальные назначения, снимки, права и изменения работ."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import AsyncSession

from tests.identity_testkit import IDENTITY_SECRET
from tests.integration.assignments.test_assignments import upload
from tests.integration.assignments.test_interactive_tests import create_test
from tests.integration.groups.test_groups_api import add_member, group
from tests.integration.scheduling.test_lessons_api import create_lesson, lesson_body
from tests.postgres_testkit import check_schema, migrate, migrated_schema
from tests.students_testkit import (
    adult_invitation,
    card,
    client_for,
    invitation,
    register_adult,
    signup,
    teacher,
)
from tutorflow.bootstrap import build_services
from tutorflow.modules.assignments.infrastructure.persistence.work_models import WorkItemRow


pytestmark = pytest.mark.anyio
BASE = "/api/v1"


async def assign(client, headers, **values):
    response = await client.post(f"{BASE}/works", json=values, headers=headers)

    assert response.status_code == 201, response.text

    return response.json()


async def detail(client, work_id):
    response = await client.get(f"{BASE}/works/{work_id}")

    assert response.status_code == 200, response.text

    return response.json()


@pytest.mark.br_131
async def test_material_library_access_and_private_marks(client, inbox, services):
    headers = await teacher(client, inbox, "library@example.com")
    a, b = await card(client, headers), await card(client, headers)
    batch = await assign(
        client,
        headers,
        card_ids=[a["id"], b["id"]],
        subject="Русский язык",
        library_only=True,
        items=[{"material": {"title": "Словарь", "text": "Надеть пальто"}}],
    )
    ids = {w["card_id"]: w["id"] for w in batch["works"]}
    item = batch["item_ids"][0]
    path = f"{BASE}/me/teachers/{a['id']}/works"


    def mark(work):
        return f"{path}/{work}/items/{item}/library"


    url = mark(ids[a["id"]])


    async def current(account):
        work = (await account.get(path)).json()["items"][0]

        assert work["library_only"] and work["subject"] == "Русский язык"
        assert work["materials"][0]["title"] == "Словарь"

        return work["materials"][0]


    async with client_for(services) as student:
        auth = await signup(
            student,
            inbox,
            await invitation(client, headers, a["id"]),
            "library-student@example.com",
        )

        assert not (await current(student))["opened"]
        assert (
            await student.put(mark(ids[b["id"]]), json={"favorite": True}, headers=auth)
        ).status_code == 404

        for changes in ({"favorite": True}, {"opened": True}, {"opened": True}):
            assert (await student.put(url, json=changes, headers=auth)).status_code == 204

        saved = await current(student)

        assert saved["favorite"] and saved["opened"]
        assert (await student.put(url, json={"favorite": False}, headers=auth)).status_code == 204
        assert not (await current(student))["favorite"] and (await current(student))["opened"]
        assert (
            await client.delete(f"{BASE}/students/cards/{a['id']}/connection", headers=headers)
        ).status_code == 204
        assert (await student.put(url, json={"favorite": True}, headers=auth)).status_code == 404

    async with client_for(services) as replacement:
        await signup(
            replacement,
            inbox,
            await invitation(client, headers, a["id"]),
            "library-new@example.com",
        )
        assert not (await current(replacement))["opened"]


async def test_work_creation_batches_recipients_items_and_shared_file(client, inbox, database):
    headers = await teacher(client, inbox, "batch-works@example.com")
    cards = [await card(client, headers) for _ in range(20)]
    uploaded = await upload(client, headers, "task.txt", b"work", "text/plain")

    assert uploaded.status_code == 201

    file_id = uploaded.json()["id"]
    statements: list[str] = []


    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)


    async def create(count):
        statements.clear()

        batch = await assign(
            client,
            headers,
            card_ids=[item["id"] for item in cards[:count]],
            items=[
                {"material": {"text": "first", "file_ids": [file_id]}},
                {"material": {"text": "second", "file_ids": [file_id]}},
            ],
        )

        return batch, len(statements)


    event.listen(database.sync_engine, "before_cursor_execute", observe)

    try:
        _, small_count = await create(3)
        batch, large_count = await create(20)
    finally:
        event.remove(database.sync_engine, "before_cursor_execute", observe)

    assert {work["card_id"] for work in batch["works"]} == {item["id"] for item in cards}

    for work in batch["works"]:
        saved = await detail(client, work["id"])

        assert [item["material"]["text"] for item in saved["items"]] == ["first", "second"]
        assert [item["id"] for item in saved["items"]] == batch["item_ids"]
        assert [item["material"]["file_ids"] for item in saved["items"]] == [[file_id], [file_id]]
        assert [file["id"] for file in saved["files"]] == [file_id]

    assert large_count <= small_count + 3


@pytest.mark.br_109
@pytest.mark.br_125
async def test_work_sources_reject_ambiguous_and_foreign_materials_atomically(
    client, inbox, services
):
    headers = await teacher(client, inbox, "source-owner@example.com")
    recipient = await card(client, headers)

    async with client_for(services) as other:
        other_headers = await teacher(other, inbox, "source-other@example.com")
        other_card = await card(other, other_headers)
        foreign_assignment = await other.post(
            f"{BASE}/assignments", json={"text": "Foreign"}, headers=other_headers
        )
        foreign_file = await upload(other, other_headers, "foreign.txt", b"secret", "text/plain")
        foreign_test = await create_test(
            other,
            other_headers,
            items=[
                {
                    "question": {
                        "text": "Choose",
                        "answer_type": "single",
                        "options": ["yes", "no"],
                        "correct_indices": [0],
                    }
                }
            ],
        )
        foreign_batch = await assign(
            other,
            other_headers,
            card_ids=[other_card["id"]],
            items=[{"material": {"text": "History"}}],
        )

        assert foreign_assignment.status_code == foreign_file.status_code == 201

        assignment_id, file_id = foreign_assignment.json()["id"], foreign_file.json()["id"]
        history = {
            "history_work_id": foreign_batch["works"][0]["id"],
            "history_item_id": foreign_batch["item_ids"][0],
        }

        for source in (
            {},
            {"assignment_id": assignment_id, "material": {"text": "Ambiguous"}},
            {"history_work_id": history["history_work_id"]},
            {"history_item_id": history["history_item_id"]},
            {"test_id": foreign_test["id"], "save_to_bank": True},
            {"assignment_id": assignment_id, "save_to_bank": True},
        ):
            response = await client.post(
                f"{BASE}/works",
                json={"card_ids": [recipient["id"]], "items": [source]},
                headers=headers,
            )

            assert response.status_code == 422, response.text
            assert response.json()["code"] == "invalid_work"

        for source, code in (
            ({"assignment_id": assignment_id}, "assignment_not_found"),
            ({"test_id": foreign_test["id"]}, "assignment_test_not_found"),
            (
                {"material": {"text": "Foreign file", "file_ids": [file_id]}},
                "assignment_file_not_found",
            ),
            (history, "work_item_not_found"),
        ):
            response = await client.post(
                f"{BASE}/works",
                json={
                    "card_ids": [recipient["id"]],
                    "items": [
                        {"material": {"text": "Must not be saved"}, "save_to_bank": True},
                        source,
                    ],
                },
                headers=headers,
            )

            assert response.status_code == 404, response.text
            assert response.json()["code"] == code

    assert (await client.get(f"{BASE}/works")).json()["items"] == []
    assert (await client.get(f"{BASE}/assignments")).json()["items"] == []


@pytest.mark.br_125
async def test_batch_and_bank_copy_roll_back_after_work_rows_are_written(
    client, inbox, database, monkeypatch
):
    from sqlalchemy import func, select

    from tutorflow.modules.assignments.infrastructure.persistence.models import AssignmentRow
    from tutorflow.modules.assignments.infrastructure.persistence.work_models import (
        WorkFileRow,
        WorkRow,
    )
    from tutorflow.modules.assignments.infrastructure.persistence.work_repository import (
        PostgresWorkRepository,
    )


    headers = await teacher(client, inbox, "work-rollback@example.com")
    recipients = [await card(client, headers) for _ in range(2)]
    uploaded = await upload(client, headers, "task.txt", b"work", "text/plain")

    assert uploaded.status_code == 201

    body = {
        "card_ids": [row["id"] for row in recipients],
        "items": [
            {
                "material": {"text": "Copy", "file_ids": [uploaded.json()["id"]]},
                "save_to_bank": True,
            }
        ],
    }
    original = PostgresWorkRepository.add_works
    reached = False


    async def fail(self, works):
        nonlocal reached
        await original(self, works)

        reached = True

        raise RuntimeError("work storage failed")


    with monkeypatch.context() as patch:
        patch.setattr(PostgresWorkRepository, "add_works", fail)

        response = await client.post(f"{BASE}/works", json=body, headers=headers)

    assert reached
    assert response.status_code == 500, response.text

    async with AsyncSession(database) as db:
        for model in (WorkRow, WorkItemRow, WorkFileRow, AssignmentRow):
            assert await db.scalar(select(func.count()).select_from(model)) == 0

    batch = await assign(client, headers, **body)

    assert {row["card_id"] for row in batch["works"]} == set(body["card_ids"])

    bank = (await client.get(f"{BASE}/assignments")).json()["items"]

    assert len(bank) == 1
    assert bank[0]["text"] == "Copy"


@pytest.mark.br_122
@pytest.mark.br_123
@pytest.mark.br_124
@pytest.mark.br_126
@pytest.mark.br_127
@pytest.mark.br_134
async def test_group_recipients_are_individual_fixed_and_card_owned(client, inbox, services):
    headers = await teacher(client, inbox, "works@example.com")
    a, b, c = [await card(client, headers, name) for name in ("А", "Б", "В")]
    first, second = [await group(client, headers, name) for name in ("1", "2")]

    for g, item in [(first, a), (first, b), (second, b), (second, c)]:
        assert (await add_member(client, headers, g["id"], item["id"])).status_code == 201

    source = {"material": {"text": "Решить пример"}}
    payload = {
        "card_ids": [a["id"], b["id"]],
        "group_ids": [first["id"], second["id"]],
        "items": [source],
    }

    assert (await client.post(f"{BASE}/works", json=payload)).status_code == 403

    for invalid in [{"items": [source]}, {"card_ids": [a["id"]], "items": []}]:
        assert (
            await client.post(f"{BASE}/works", json=invalid, headers=headers)
        ).status_code == 422

    batch = await assign(client, headers, **payload)
    works = {w["card_id"]: w for w in batch["works"]}

    assert set(works) == {a["id"], b["id"], c["id"]}
    assert len({w["id"] for w in works.values()}) == 3
    assert (
        await client.delete(f"{BASE}/groups/{first['id']}/members/{a['id']}", headers=headers)
    ).status_code == 204
    assert (
        await client.post(f"{BASE}/students/cards/{a['id']}/archive", headers=headers)
    ).status_code == 200
    assert (
        await client.post(
            f"{BASE}/works", json={"card_ids": [a["id"]], "items": [source]}, headers=headers
        )
    ).status_code == 409
    assert (await detail(client, works[a["id"]]["id"]))["archived"]

    listed = await client.get(f"{BASE}/works", params={"batch_id": batch["batch_id"]})

    assert listed.status_code == 200
    assert {row["id"] for row in listed.json()["items"]} == {w["id"] for w in works.values()}
    assert (
        await client.patch(
            f"{BASE}/work-batches/{batch['batch_id']}/deadline",
            json={"card_ids": [a["id"]], "due_at": None},
            headers=headers,
        )
    ).status_code == 409

    async with client_for(services) as other:
        other_headers = await teacher(other, inbox, "other@example.com")

        assert (await other.get(f"{BASE}/works/{works[b['id']]['id']}")).status_code == 404
        assert (
            await other.post(f"{BASE}/works", json=payload, headers=other_headers)
        ).status_code == 404

    assert (
        await client.delete(f"{BASE}/students/cards/{a['id']}", headers=headers)
    ).status_code == 204
    assert (await client.get(f"{BASE}/works/{works[a['id']]['id']}")).status_code == 404
    assert (await client.get(f"{BASE}/works/{works[b['id']]['id']}")).status_code == 200


@pytest.mark.br_124
async def test_group_recipients_are_rechecked_before_assignment(client, inbox, monkeypatch):
    from asyncio import Event, create_task, wait_for

    from tutorflow.integrations.scheduling import PostgresLessonGroups


    headers = await teacher(client, inbox, "work-group-race@example.com")
    first, second = await card(client, headers), await card(client, headers)
    recipients = await group(client, headers, "Группа")

    assert (await add_member(client, headers, recipients["id"], first["id"])).status_code == 201

    entered, release = Event(), Event()
    original = PostgresLessonGroups.recipient_groups


    async def pause(self, group_ids, teacher_id, limit, *, lock):
        result = await original(self, group_ids, teacher_id, limit, lock=lock)

        if not lock and not entered.is_set():
            entered.set()
            await release.wait()

        return result


    body = {"group_ids": [recipients["id"]], "items": [{"material": {"text": "Task"}}]}

    with monkeypatch.context() as patch:
        patch.setattr(PostgresLessonGroups, "recipient_groups", pause)

        pending = create_task(client.post(f"{BASE}/works", json=body, headers=headers))

        try:
            await wait_for(entered.wait(), 10)

            added = await wait_for(add_member(client, headers, recipients["id"], second["id"]), 10)

            assert added.status_code == 201, added.text
        finally:
            release.set()

            response = await wait_for(pending, 10)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "work_conflict"
    assert (await client.get(f"{BASE}/works")).json()["items"] == []

    assigned = await assign(client, headers, **body)

    assert {row["card_id"] for row in assigned["works"]} == {first["id"], second["id"]}


@pytest.mark.br_104
@pytest.mark.br_107
@pytest.mark.br_109
@pytest.mark.br_116
@pytest.mark.br_125
@pytest.mark.br_131
async def test_snapshots_files_opening_and_current_student_history(
    client, inbox, services, monkeypatch
):
    headers = await teacher(client, inbox, "works@example.com")
    a, b = await card(client, headers), await card(client, headers)
    file_response = await upload(client, headers, "task.txt", b"work", "text/plain")

    assert file_response.status_code == 201, file_response.text

    file_id = file_response.json()["id"]
    saved = await client.post(
        f"{BASE}/assignments", json={"text": "Original", "file_ids": [file_id]}, headers=headers
    )

    assert saved.status_code == 201, saved.text

    material_id = saved.json()["id"]
    test = await create_test(
        client,
        headers,
        items=[
            {
                "question": {
                    "text": "Question",
                    "answer_type": "single",
                    "options": ["yes", "no"],
                    "correct_indices": [0],
                    "private_note": "secret",
                    "explanation": "hidden",
                    "file_ids": [file_id],
                }
            }
        ],
    )
    draft = await create_test(client, headers)
    rejected = await client.post(
        f"{BASE}/works",
        json={"card_ids": [a["id"]], "items": [{"test_id": draft["id"]}]},
        headers=headers,
    )

    assert rejected.status_code == 409, rejected.text

    now = datetime.now(UTC)

    monkeypatch.setattr(services.works, "clock", lambda: now)

    batch = await assign(
        client,
        headers,
        card_ids=[a["id"], b["id"]],
        items=[
            {"assignment_id": material_id},
            {"test_id": test["id"]},
            {"material": {"text": "inline"}},
        ],
        opens_at=(now + timedelta(hours=1)).isoformat(),
    )
    works = {w["card_id"]: w for w in batch["works"]}
    work_id = works[a["id"]]["id"]
    first_item = batch["item_ids"][0]

    assert (
        await client.delete(f"{BASE}/assignments/{material_id}", headers=headers)
    ).status_code == 204
    assert (
        await client.delete(f"{BASE}/assignment-tests/{test['id']}", headers=headers)
    ).status_code == 204
    assert (
        await client.delete(f"{BASE}/assignment-files/{file_id}", headers=headers)
    ).status_code == 409

    owner_detail = await detail(client, work_id)

    assert owner_detail["items"][0]["material"]["text"] == "Original"
    assert owner_detail["items"][1]["test"]["items"][0]["correct_indices"] == [0]
    assert not (await client.get(f"{BASE}/assignments")).json()["items"]

    copied = await client.post(
        f"{BASE}/works/{work_id}/items/{first_item}/save-to-bank", headers=headers
    )

    assert copied.status_code == 201, copied.text
    assert (await client.get(f"{BASE}/assignments/{copied.json()['id']}")).json()[
        "text"
    ] == "Original"

    reused = await assign(
        client,
        headers,
        card_ids=[a["id"]],
        items=[{"history_work_id": work_id, "history_item_id": first_item}],
    )

    assert (await detail(client, reused["works"][0]["id"]))["items"][0]["material"][
        "text"
    ] == "Original"

    token = await invitation(client, headers, a["id"])

    async with client_for(services) as student:
        student_headers = await signup(student, inbox, token, "student@example.com")

        path = f"{BASE}/me/teachers/{a['id']}/works/{work_id}"
        file_path = f"{path}/items/{first_item}/files/{file_id}"
        closed = await student.get(path)

        assert closed.status_code == 200, closed.text
        assert closed.json()["items"] is None and not closed.json()["files"]
        assert not closed.json()["materials"]

        mark_url = f"{path}/items/{first_item}/library"

        assert (
            await student.put(mark_url, json={"opened": True}, headers=student_headers)
        ).status_code == 403
        assert (await student.get(file_path)).status_code == 403

        now += timedelta(hours=2)
        opened = await student.get(path)

        assert opened.status_code == 200, opened.text
        assert opened.json()["items"][0]["material"]["text"] == "Original"
        assert [m["item_id"] for m in opened.json()["materials"]] == [
            first_item,
            batch["item_ids"][2],
        ]
        assert opened.json()["materials"][0]["filename"] == "task.txt"

        test_url = f"{path}/items/{batch['item_ids'][1]}/library"

        assert (
            await student.put(test_url, json={"opened": True}, headers=student_headers)
        ).status_code == 404
        assert all(
            key not in opened.text
            for key in [
                "correct_indices",
                "private_note",
                "explanation",
                "secret",
                "hidden",
                "teacher_id",
                "batch_id",
            ]
        )
        assert (await student.get(file_path)).content == b"work"
        assert (await student.get(f"{BASE}/works/{work_id}")).status_code == 403
        assert (
            await student.post(f"{BASE}/works", json={}, headers=student_headers)
        ).status_code == 403
        assert (
            await student.get(f"{BASE}/me/teachers/{a['id']}/works/{works[b['id']]['id']}")
        ).status_code == 404
        assert (
            await client.delete(f"{BASE}/students/cards/{a['id']}/connection", headers=headers)
        ).status_code == 204
        assert (await student.get(path)).status_code == 404
        assert (await student.get(file_path)).status_code == 404

        replacement_token = await invitation(client, headers, a["id"])

        async with client_for(services) as replacement:
            await signup(replacement, inbox, replacement_token, "replacement@example.com")

            assert (await replacement.get(path)).json()["items"][0]["material"][
                "text"
            ] == "Original"
            assert (await replacement.get(file_path)).content == b"work"
            assert (await student.get(path)).status_code == 404

    adult_token = await adult_invitation(client, headers, a["id"])

    async with client_for(services) as adult:
        await register_adult(adult, inbox, adult_token["token"], "adult@example.com")

        assert (await adult.get(path)).status_code == 403
        assert (await adult.get(f"{BASE}/works/{work_id}")).status_code == 403


@pytest.mark.br_128
@pytest.mark.br_129
@pytest.mark.br_130
@pytest.mark.br_132
async def test_batch_correction_deadlines_and_cancellation_preserve_started(
    client, inbox, database
):
    headers = await teacher(client, inbox, "works@example.com")
    a, b = await card(client, headers), await card(client, headers)
    batch = await assign(
        client, headers, card_ids=[a["id"], b["id"]], items=[{"material": {"text": "Original"}}]
    )
    works = {w["card_id"]: w for w in batch["works"]}
    a_id, b_id = works[a["id"]]["id"], works[b["id"]]["id"]
    item_id = batch["item_ids"][0]

    async with AsyncSession(database) as session, session.begin():
        await session.execute(
            update(WorkItemRow)
            .where(WorkItemRow.work_id == UUID(a_id))
            .values(started_at=datetime.now(UTC))
        )

    path = f"{BASE}/work-batches/{batch['batch_id']}"
    response = await client.patch(
        f"{path}/items/{item_id}",
        json={"source": {"material": {"text": "Corrected"}}},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"changed": [b_id], "unchanged": [a_id]}
    assert (await detail(client, a_id))["items"][0]["material"]["text"] == "Original"
    assert (await detail(client, b_id))["items"][0]["material"]["text"] == "Corrected"

    deadline = datetime.now(UTC) + timedelta(days=2)

    assert (
        await client.patch(
            f"{path}/deadline",
            json={"card_ids": [a["id"]], "due_at": deadline.isoformat(), "allow_late": False},
            headers=headers,
        )
    ).status_code == 200

    changed = await detail(client, a_id)

    assert not changed["allow_late"]
    assert datetime.fromisoformat(changed["due_at"]) == deadline
    assert (await detail(client, b_id))["due_at"] is None and (await detail(client, b_id))[
        "allow_late"
    ]

    cancelled = await client.post(f"{path}/cancel", json={}, headers=headers)

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json() == {"deleted": [b_id], "cancelled": [a_id], "unchanged": []}
    assert (await detail(client, a_id))["cancelled_at"]
    assert (await client.get(f"{BASE}/works/{b_id}")).status_code == 404


@pytest.mark.br_122
@pytest.mark.br_133
async def test_lesson_snapshot_recipients_support_exclusions(database, inbox):
    clock = [datetime.now(UTC)]
    services = await build_services(
        database, IDENTITY_SECRET, inbox, secure_cookie=True, lesson_clock=lambda: clock[0]
    )

    async with client_for(services) as client:
        headers = await teacher(client, inbox, "works@example.com")
        a, b = await card(client, headers), await card(client, headers)
        lesson = await create_lesson(
            client, headers, lesson_body([a["id"], b["id"]], subject="Алгебра")
        )
        clock[0] += timedelta(days=3)
        completed = await client.post(
            f"{BASE}/lessons/{lesson['id']}/completion",
            json={
                "expected_version": 1,
                "outcome": "held",
                "attendance": [
                    {"card_id": a["id"], "attendance": "present"},
                    {"card_id": b["id"], "attendance": "absent"},
                ],
            },
            headers=headers,
        )

        assert completed.status_code == 200, completed.text

        response = await client.get(f"{BASE}/lessons/{lesson['id']}/assignment-recipients")

        assert response.status_code == 200, response.text
        assert {row["card_id"] for row in response.json()} == {a["id"], b["id"]}

        everyone = await assign(
            client,
            headers,
            lesson_id=lesson["id"],
            items=[{"material": {"text": "Всем участникам"}}],
        )

        assert {row["card_id"] for row in everyone["works"]} == {a["id"], b["id"]}

        batch = await assign(
            client,
            headers,
            lesson_id=lesson["id"],
            exclude_card_ids=[b["id"]],
            items=[{"material": {"text": "Задание"}}],
        )

        assert len(batch["works"]) == 1
        assert batch["works"][0]["subject"] == "Алгебра"
        assert batch["works"][0]["card_id"] == a["id"]
        assert batch["works"][0]["lesson_id"] == lesson["id"]

        async with client_for(services) as other:
            other_headers = await teacher(other, inbox, "other@example.com")

            assert (
                await other.get(f"{BASE}/lessons/{lesson['id']}/assignment-recipients")
            ).status_code == 404
            assert (
                await other.post(
                    f"{BASE}/works",
                    json={"lesson_id": lesson["id"], "items": [{"material": {"text": "X"}}]},
                    headers=other_headers,
                )
            ).status_code == 404


async def test_work_migration_schema(cluster, inbox):
    async with migrated_schema(cluster) as engine:
        services = await build_services(engine, IDENTITY_SECRET, inbox, secure_cookie=True)

        async with client_for(services) as client:
            headers = await teacher(client, inbox, "migration@example.com")
            recipient = await card(client, headers)
            test = await create_test(client, headers, items=[{"question": {"text": "Вопрос"}}])

            await migrate(engine, "0020", downgrade=True)
            await migrate(engine, "head")
            await check_schema(engine)

            batch = await assign(
                client, headers, card_ids=[recipient["id"]], items=[{"test_id": test["id"]}]
            )
            work_id = batch["works"][0]["id"]

            assert (await detail(client, work_id))["items"][0]["test"]["id"] == test["id"]

            with pytest.raises(ValueError, match="Откат потеряет назначенные работы"):
                await migrate(engine, "0020", downgrade=True)

            assert (await detail(client, work_id))["id"] == work_id
            assert (
                await client.post(
                    f"{BASE}/work-batches/{batch['batch_id']}/cancel", json={}, headers=headers
                )
            ).status_code == 200

            await migrate(engine, "0020", downgrade=True)
            await migrate(engine, "head")

            assert (await client.get(f"{BASE}/assignment-tests/{test['id']}")).status_code == 200


@pytest.mark.parametrize("auto", [False, True])
async def test_test_attempt_keeps_snapshot_partial_answers_and_expected_receipt(
    client, services, inbox, monkeypatch, auto
):
    now = datetime.now(UTC)

    monkeypatch.setattr(services.works, "clock", lambda: now)

    headers = await teacher(client, inbox, "attempt-teacher@example.com")
    recipient = await card(client, headers)
    token = await invitation(client, headers, recipient["id"])
    test = await create_test(
        client,
        headers,
        time_limit_seconds=120,
        shuffle=True,
        items=[
            {
                "question": {
                    "text": "Выберите",
                    "answer_type": "single",
                    "options": ["Да", "Нет"],
                    "correct_indices": [0],
                }
            },
            {"question": {"text": "Поясните"}},
        ],
    )
    batch = await assign(
        client, headers, card_ids=[recipient["id"]], items=[{"test_id": test["id"]}]
    )
    work_id = batch["works"][0]["id"]
    work_path = f"{BASE}/me/teachers/{recipient['id']}/works/{work_id}"
    attempt_path = f"{work_path}/items/{batch['item_ids'][0]}/test-attempt"

    async with client_for(services) as student:
        student_headers = await signup(student, inbox, token, "attempt-student@example.com")
        visible = (await student.get(work_path)).json()["items"][0]

        assert visible["attempt"] is None
        assert "correct_indices" not in visible["test"]["items"][0]

        question_id = visible["test"]["items"][0]["id"]
        started = await student.post(attempt_path, headers=student_headers)

        assert started.status_code == 200, started.text

        attempt = started.json()

        assert set(attempt["question_order"]) == {item["id"] for item in visible["test"]["items"]}

        response = await student.put(
            f"{attempt_path}/answers/{question_id}",
            json={"revision": attempt["revision"], "answer": [0]},
            headers=student_headers,
        )

        assert response.status_code == 200, response.text
        assert response.json()["answers"] == {question_id: [0]}
        assert (await detail(client, work_id))["items"][0]["submission"] is None

        if auto:
            now += timedelta(minutes=3)
            attempted_late = await student.put(
                f"{attempt_path}/answers/{question_id}",
                json={"revision": response.json()["revision"], "answer": [1]},
                headers=student_headers,
            )

            assert attempted_late.json()["submitted_at"] == attempt["expires_at"]

        submit = await student.post(
            f"{attempt_path}/submit",
            json={"revision": response.json()["revision"]},
            headers=student_headers,
        )

        assert submit.status_code == 200, submit.text
        assert submit.json()["answers"] == {question_id: [0]}
        assert submit.json()["question_order"] == attempt["question_order"]
        assert submit.json()["submitted_at"] is not None

        replay = await student.post(
            f"{attempt_path}/submit",
            json={"revision": 1},
            headers=student_headers,
        )

        assert replay.status_code == 200
        assert {k: v for k, v in replay.json().items() if k != "observed_at"} == {
            k: v for k, v in submit.json().items() if k != "observed_at"
        }

    received = (await detail(client, work_id))["items"][0]["submission"]

    assert received["answers"] == {question_id: [0]}
    assert received["automatic_points"] == {question_id: 1}


async def test_review_publication_restricts_results_and_preserves_snapshot(client, services, inbox):
    headers = await teacher(client, inbox, "review-teacher@example.com")
    recipient = await card(client, headers)
    student_token = await invitation(client, headers, recipient["id"])
    adult_token = (await adult_invitation(client, headers, recipient["id"]))["token"]
    test = await create_test(
        client,
        headers,
        items=[
            {
                "question": {
                    "text": "Выберите",
                    "answer_type": "single",
                    "options": ["Да", "Нет"],
                    "correct_indices": [0],
                    "private_note": "ЗАКРЫТО",
                }
            },
            {"question": {"text": "Поясните", "points": 3, "explanation": "Пример ответа"}},
        ],
    )
    source = {"test_id": test["id"], "test_version": test["content_version"]}
    batch = await assign(client, headers, card_ids=[recipient["id"]], items=[source])
    work_id = batch["works"][0]["id"]
    item_id = batch["item_ids"][0]
    path = f"{BASE}/me/teachers/{recipient['id']}/works/{work_id}"
    attempt_path = f"{path}/items/{item_id}/test-attempt"
    result_path = f"{BASE}/me/students/{recipient['id']}/work-results"
    review_path = f"{BASE}/works/{work_id}/items/{item_id}/review"
    choice_id, text_id = [item["id"] for item in test["items"]]
    edit = await client.put(
        f"{BASE}/assignment-tests/{test['id']}",
        json={"title": "Новая версия", "items": [{"item_id": choice_id}, {"item_id": text_id}]},
        headers=headers,
    )

    assert edit.status_code == 200, edit.text

    stale = await client.post(
        f"{BASE}/works", json={"card_ids": [recipient["id"]], "items": [source]}, headers=headers
    )

    assert stale.status_code == 409 and stale.json()["code"] == "assignment_test_version_conflict"
    assert (await detail(client, work_id))["items"][0]["test"]["content_version"] == test[
        "content_version"
    ]

    async with (
        client_for(services) as pupil,
        client_for(services) as adult,
        client_for(services) as stranger,
    ):
        pupil_headers = await signup(pupil, inbox, student_token, "review-pupil@example.com")
        adult_headers = await register_adult(adult, inbox, adult_token, "review-adult@example.com")
        stranger_headers = await teacher(stranger, inbox, "review-stranger@example.com")
        attempt = (await pupil.post(attempt_path, headers=pupil_headers)).json()

        for question_id, answer in ((choice_id, [0]), (text_id, "Мой ответ")):
            saved = await pupil.put(
                f"{attempt_path}/answers/{question_id}",
                json={"revision": attempt["revision"], "answer": answer},
                headers=pupil_headers,
            )

            assert saved.status_code == 200, saved.text

            attempt = saved.json()

        assert (
            await pupil.post(
                f"{attempt_path}/submit",
                json={"revision": attempt["revision"]},
                headers=pupil_headers,
            )
        ).status_code == 200

        queue = (await client.get(f"{BASE}/work-reviews")).json()["items"]

        assert queue[0]["id"] == work_id

        summary = queue[0]["reviews"][0]

        assert summary["graded"] == summary["automatic"] == 1
        assert summary["total"] == 2 and summary["maximum"] == 4
        assert "answers" not in summary and "answer_key" not in summary
        assert not summary["published"]
        assert (await pupil.get(path)).json()["items"][0]["result"] is None
        assert (await adult.get(result_path)).json()["items"] == []

        notifications = f"{BASE}/me/notifications"

        for account, role in ((pupil, "student"), (adult, "adult")):
            feed = await account.get(notifications, params={"role": role})

            assert feed.status_code == 200, feed.text
            assert [(notice["kind"], notice["work_id"]) for notice in feed.json()] == [
                ("work_assigned", work_id)
            ]

        command = {
            "revision": 0,
            "manual_points": {text_id: 2},
            "comment": "Разберите пример",
            "publish": True,
        }

        assert (
            await stranger.put(review_path, json=command, headers=stranger_headers)
        ).status_code == 404
        assert (
            await adult.put(review_path, json=command, headers=adult_headers)
        ).status_code == 403

        rows = (await client.get(f"{BASE}/works")).json()["items"]
        pending = next(row for row in rows if row["id"] == work_id)["progress"][0]

        assert pending["points"] is None and pending["maximum_points"] is None

        published = await client.put(review_path, json=command, headers=headers)

        assert published.status_code == 200, published.text
        assert published.json()["published"]["points"] == 3

        rows = (await client.get(f"{BASE}/works")).json()["items"]
        progress = next(row for row in rows if row["id"] == work_id)["progress"][0]

        assert progress["submitted_at"] and progress["published_at"]
        assert progress["started"] and not progress["paper"]
        assert not progress["has_unpublished_changes"]
        assert progress["questions"] == []
        assert progress["points"] == 3 and progress["maximum_points"] == 4
        assert (await client.put(review_path, json=command, headers=headers)).status_code == 409

        for account, role in ((pupil, "student"), (adult, "adult")):
            feed = (await account.get(notifications, params={"role": role})).json()

            assert [(notice["kind"], notice["work_id"]) for notice in feed] == [
                ("result_published", work_id),
                ("work_assigned", work_id),
            ]
            assert "Мой ответ" not in str(feed) and "correct_indices" not in str(feed)
            assert (await account.get(notifications, params={"role": role})).json() == feed

        assert (await client.get(f"{BASE}/work-reviews")).json()["items"] == []

        history = (await client.get(f"{BASE}/work-reviews?pending=false")).json()["items"]
        final = history[0]["reviews"][0]

        assert final["published"] and final["points"] == 3 and final["graded"] == 2

        response = await pupil.get(path)
        result = response.json()["items"][0]["result"]

        assert result["points"] == 3 and result["maximum_points"] == 4
        assert result["keys"][choice_id]["correct_indices"] == [0]
        assert result["keys"][text_id]["explanation"] == "Пример ответа"
        assert "ЗАКРЫТО" not in response.text

        observer = await adult.get(result_path)

        assert observer.json()["items"][0]["results"][0]["points"] == 3
        assert "Мой ответ" not in observer.text and "correct_indices" not in observer.text


@pytest.mark.br_117
async def test_short_answer_queue_keeps_keys_private_until_explicit_publication(
    client, services, inbox
):
    headers = await teacher(client, inbox, "review-keys@example.com")
    recipient = await card(client, headers)
    token = await invitation(client, headers, recipient["id"])
    test = await create_test(
        client,
        headers,
        items=[
            {
                "question": {
                    "text": "Полторы единицы",
                    "answer_type": "short",
                    "answer_key": "1,5\nполтора",
                }
            },
            {
                "question": {
                    "text": "Столица",
                    "answer_type": "short",
                    "answer_key": "Нью-Дели\nNew Delhi",
                }
            },
            {"question": {"text": "Пароним", "answer_type": "short"}},
        ],
    )
    batch = await assign(
        client, headers, card_ids=[recipient["id"]], items=[{"test_id": test["id"]}]
    )
    work_id = batch["works"][0]["id"]
    item_id = batch["item_ids"][0]
    path = f"{BASE}/me/teachers/{recipient['id']}/works/{work_id}"
    url = f"{path}/items/{item_id}/test-attempt"
    review_path = f"{BASE}/works/{work_id}/items/{item_id}/review"
    first, second, manual = [q["id"] for q in test["items"]]

    async with client_for(services) as pupil:
        auth = await signup(pupil, inbox, token, "short-pupil@example.com")
        attempt = (await pupil.post(url, headers=auth)).json()

        for key, answer in ((first, "1.5"), (second, "new    DELHI"), (manual, "надел")):
            saved = await pupil.put(
                f"{url}/answers/{key}",
                headers=auth,
                json={"revision": attempt["revision"], "answer": answer},
            )

            assert saved.status_code == 200

            attempt = saved.json()

        submit = await pupil.post(
            f"{url}/submit", headers=auth, json={"revision": attempt["revision"]}
        )

        assert submit.status_code == 200
        assert "answer_key" not in (await pupil.get(path)).text

        queue = (await client.get(f"{BASE}/work-reviews")).json()["items"][0]["reviews"][0]

        assert queue["graded"] == queue["automatic"] == queue["points"] == 2
        assert queue["total"] == 3 and not queue["published"]

        submitted = (await detail(client, work_id))["items"][0]["submission"]

        assert submitted["automatic_points"] == {first: 1, second: 1}

        command = {"revision": 0, "publish": True, "manual_points": {}}
        incomplete = await client.put(review_path, json=command, headers=headers)

        assert incomplete.json()["code"] == "work_review_incomplete"

        draft = await client.put(
            review_path,
            json={**command, "manual_points": {manual: 1}, "publish": False},
            headers=headers,
        )

        assert draft.status_code == 200
        assert (await pupil.get(path)).json()["items"][0]["result"] is None

        row = (await client.get(f"{BASE}/work-reviews")).json()["items"][0]["reviews"][0]

        assert row["graded"] == 3 and not row["published"]

        published = await client.put(
            review_path,
            json={**command, "revision": 1, "manual_points": {manual: 1, first: 0}},
            headers=headers,
        )

        assert published.status_code == 200

        result = (await pupil.get(path)).json()["items"][0]["result"]

        assert result["points"] == 2
        assert result["keys"][first]["answer_key"] == "1,5\nполтора"
