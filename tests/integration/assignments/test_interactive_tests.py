"""Проверки конструктора тестов, снимков вопросов, доступа и миграции."""

from asyncio import gather
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.identity_testkit import seed_account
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
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.tests import AnswerType, QuestionSpec
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.infrastructure.persistence.models import AssignmentRow
from tutorflow.modules.assignments.infrastructure.persistence.test_repository import (
    decode_test_snapshot,
    encode_test_snapshot,
)
from tutorflow.modules.identity import Actor, Role


pytestmark = pytest.mark.anyio
BASE = "/api/v1"
QUESTIONS = f"{BASE}/assignment-questions"
TESTS = f"{BASE}/assignment-tests"


async def create_question(client, headers, **values):
    response = await client.post(QUESTIONS, json=values, headers=headers)

    assert response.status_code == 201, response.text

    return response.json()


async def create_test(client, headers, **values):
    response = await client.post(TESTS, json=values, headers=headers)

    assert response.status_code == 201, response.text

    return response.json()


@pytest.mark.br_110
@pytest.mark.br_111
@pytest.mark.br_112
@pytest.mark.br_113
@pytest.mark.br_114
@pytest.mark.br_115
@pytest.mark.br_116
@pytest.mark.br_119
@pytest.mark.br_120
@pytest.mark.br_121
async def test_constructor_drafts_snapshots_copy_preview_and_readiness(client, inbox, services):
    headers = await teacher(client, inbox, "constructor@example.com")
    question = await create_question(
        client,
        headers,
        text="**Выберите** $x^2$",
        answer_type="multiple",
        options=["1", "2", "3"],
        correct_indices=[0, 2],
        private_note="Только преподавателю",
        explanation="Пояснение",
        points=3,
    )
    draft = await create_test(client, headers, items=[{"question": {"answer_type": "single"}}])

    assert not draft["ready"] and not draft["items"][0]["ready"]

    actor = Actor(UUID((await client.get(f"{BASE}/me")).json()["id"]), Role.TEACHER, None)
    model = await services.tests.get_test(actor, UUID(draft["id"]))

    with pytest.raises(AssignmentError) as incomplete:
        model.require_ready()

    assert incomplete.value.code == "assignment_test_incomplete"

    path = f"{TESTS}/{draft['id']}"
    updated = await client.put(
        path,
        headers=headers,
        json={
            "title": "Проверка",
            "shuffle": True,
            "time_limit_seconds": 300,
            "items": [
                {"question_id": question["id"], "points": 5},
                {"question": {"text": "Свободный ответ"}},
                {"question": {"text": "Короткий ответ", "answer_type": "short"}},
                {
                    "question": {
                        "text": "Один ответ",
                        "answer_type": "single",
                        "options": ["А", "Б"],
                        "correct_indices": [1],
                    },
                },
            ],
        },
    )

    assert updated.status_code == 200, updated.text

    original = updated.json()

    assert original["ready"] and original["shuffle"] and original["time_limit_seconds"] == 300
    assert (await client.get(TESTS, params={"q": "ПРОВЕРКА"})).json()["items"] == [original]
    assert (await client.get(TESTS, params={"q": "Не существует"})).json()["items"] == []
    assert [item["points"] for item in original["items"]] == [5, 1, 1, 1]
    assert [item["answer_type"] for item in original["items"]] == [
        "multiple",
        "free",
        "short",
        "single",
    ]

    bank = (await client.get(QUESTIONS)).json()["items"]

    assert len(bank) == 1

    saved = await client.post(
        f"{path}/items/{original['items'][3]['id']}/bank", json={}, headers=headers
    )

    assert saved.status_code == 201, saved.text

    bank = (await client.get(QUESTIONS)).json()["items"]

    assert len(bank) == 2
    assert next(item for item in bank if item["id"] == question["id"])["points"] == 3

    bank_update = await client.put(
        f"{QUESTIONS}/{question['id']}", headers=headers, json={"text": "Изменение банка"}
    )

    assert bank_update.status_code == 200, bank_update.text
    assert (
        await client.delete(f"{QUESTIONS}/{question['id']}", headers=headers)
    ).status_code == 204
    assert (await client.get(path)).json() == original

    preview = (await client.get(f"{path}/preview")).json()

    assert preview["items"][0]["text"] == "**Выберите** $x^2$"
    assert preview["items"][0]["options"] == ["1", "2", "3"]
    assert not (
        {"correct_indices", "private_note", "explanation", "points"} & preview["items"][0].keys()
    )

    copied = await client.post(f"{path}/copy", headers=headers)

    assert copied.status_code == 201, copied.text

    copy = copied.json()

    assert copy["id"] != original["id"]
    assert copy["items"][0]["id"] != original["items"][0]["id"]

    reordered = await client.put(
        path,
        headers=headers,
        json={"items": [{"item_id": item["id"]} for item in reversed(original["items"])]},
    )

    assert reordered.status_code == 200, reordered.text
    assert [item["id"] for item in reordered.json()["items"]] == [
        item["id"] for item in reversed(original["items"])
    ]
    assert (await client.get(f"{TESTS}/{copy['id']}")).json() == copy

    edited = await client.put(
        path,
        headers=headers,
        json={
            "items": [{"item_id": original["items"][0]["id"], "question": {"text": "Исправлено"}}]
        },
    )

    assert (
        edited.status_code == 200 and edited.json()["items"][0]["id"] == original["items"][0]["id"]
    )
    assert (await client.get(f"{TESTS}/{copy['id']}")).json() == copy

    ready = await services.tests.get_test(actor, UUID(copy["id"]))

    ready.require_ready()
    assert decode_test_snapshot(encode_test_snapshot(ready)) == ready


@pytest.mark.br_110
@pytest.mark.br_112
@pytest.mark.br_116
@pytest.mark.br_117
@pytest.mark.br_118
async def test_question_readiness_and_exact_choice_scoring(client, inbox):
    headers = await teacher(client, inbox, "answers@example.com")

    for bad in (
        {"answer_type": "single", "options": ["А", "Б"], "correct_indices": [0, 1]},
        {"answer_type": "multiple", "options": ["А", "Б"], "correct_indices": [2]},
        {"answer_type": "single", "options": ["А", ""], "correct_indices": [0]},
        {"answer_type": "free", "options": ["А", "Б"], "correct_indices": []},
    ):
        result = await client.post(QUESTIONS, json={"text": "Вопрос", **bad}, headers=headers)

        assert result.status_code == 422, result.text

        saved = await create_test(client, headers, items=[{"question": {"text": "Вопрос", **bad}}])

        assert not saved["ready"]

    spec = QuestionSpec(MaterialContent("Вопрос"), AnswerType.MULTIPLE, ("А", "Б", "В"), (0, 2), 4)

    assert spec.automatic_points((2, 0)) == 4
    assert spec.automatic_points((0,)) == 0
    assert spec.automatic_points((0, 1, 2)) == 0
    assert spec.automatic_points(()) == 0
    assert QuestionSpec(MaterialContent("Текст"), AnswerType.SHORT).automatic_points(()) is None
    assert QuestionSpec(MaterialContent("Текст")).automatic_points(()) is None


@pytest.mark.br_109
@pytest.mark.br_110
@pytest.mark.br_115
@pytest.mark.br_120
@pytest.mark.br_121
async def test_shared_files_collections_and_owner_isolation(client, inbox, services):
    headers = await teacher(client, inbox, "question-owner@example.com")
    collection = await client.post(
        f"{BASE}/assignment-collections", json={"title": "Тесты"}, headers=headers
    )

    assert collection.status_code == 201, collection.text

    collection_id = collection.json()["id"]

    uploaded = await client.post(
        f"{BASE}/assignment-files",
        params={"filename": "question.txt"},
        content=b"condition",
        headers={**headers, "content-type": "application/octet-stream"},
    )

    assert uploaded.status_code == 201, uploaded.text

    file_id = uploaded.json()["id"]

    question = await create_question(
        client,
        headers,
        title="Уравнения",
        file_ids=[file_id],
        tags=["Алгебра"],
        collection_ids=[collection_id],
    )

    assert (
        await client.get(
            QUESTIONS, params={"q": "уравнения", "tag": "АЛГЕБРА", "collection_id": collection_id}
        )
    ).json()["items"] == [question]

    copied = await client.post(f"{QUESTIONS}/{question['id']}/copy", headers=headers)

    assert copied.status_code == 201 and copied.json()["id"] != question["id"]
    assert (
        await client.delete(f"{QUESTIONS}/{copied.json()['id']}", headers=headers)
    ).status_code == 204

    test = await create_test(client, headers, items=[{"question_id": question["id"]}])
    question_path = f"{QUESTIONS}/{question['id']}"
    test_path = f"{TESTS}/{test['id']}"
    file_path = f"{BASE}/assignment-files/{file_id}"

    assert (await client.delete(file_path, headers=headers)).status_code == 409
    assert (await client.get(f"{question_path}/files/{file_id}")).content == b"condition"
    assert (await client.post(TESTS, json={})).status_code == 403
    assert (await client.put(test_path, json={})).status_code == 403

    async with (
        client_for(services) as stranger,
        client_for(services) as student,
        client_for(services) as adult,
    ):
        foreign = await teacher(stranger, inbox, "question-stranger@example.com")
        item = await card(client, headers)
        token = await invitation(client, headers, item["id"])
        student_headers = await signup(student, inbox, token, "question-student@example.com")
        invite = await adult_invitation(client, headers, item["id"])
        adult_headers = await register_adult(
            adult, inbox, invite["token"], "question-adult@example.com"
        )

        for url in (
            question_path,
            test_path,
            f"{test_path}/preview",
            f"{test_path}/files/{file_id}",
        ):
            assert (await stranger.get(url)).status_code == 404
            assert (await student.get(url)).status_code == 403
            assert (await adult.get(url)).status_code == 403

        assert (await stranger.put(test_path, json={}, headers=foreign)).status_code == 404
        assert (
            await stranger.post(
                TESTS, json={"items": [{"question_id": question["id"]}]}, headers=foreign
            )
        ).status_code == 404
        assert (
            await stranger.post(QUESTIONS, json={"file_ids": [file_id]}, headers=foreign)
        ).status_code == 404
        assert (await student.post(TESTS, json={}, headers=student_headers)).status_code == 403
        assert (await adult.post(TESTS, json={}, headers=adult_headers)).status_code == 403

    assert (
        await client.delete(f"{BASE}/assignment-collections/{collection_id}", headers=headers)
    ).status_code == 204
    assert (await client.get(question_path)).json()["collection_ids"] == []
    assert (await client.delete(question_path, headers=headers)).status_code == 204
    assert (await client.delete(file_path, headers=headers)).status_code == 409

    download = await client.get(f"{test_path}/files/{file_id}")

    assert (
        download.content == b"condition" and download.headers["x-content-type-options"] == "nosniff"
    )
    assert (await client.delete(test_path, headers=headers)).status_code == 204
    assert (await client.delete(file_path, headers=headers)).status_code == 204


@pytest.mark.br_111
@pytest.mark.br_116
async def test_constructor_json_limits_are_scoped(client, inbox):
    headers = await teacher(client, inbox, "large-test@example.com")
    text = "a" * 80_000
    payload = {"items": [{"question": {"text": text}}]}
    created = await client.post(TESTS, json=payload, headers=headers)

    assert created.status_code == 201 and created.json()["items"][0]["text"] == text

    updated = await client.put(f"{TESTS}/{created.json()['id']}", json=payload, headers=headers)

    assert updated.status_code == 200 and updated.json()["ready"]
    assert (await client.post(f"{BASE}/auth/login", json={"padding": text})).status_code == 413
    assert (
        await client.post(TESTS, json={"padding": "a" * (2 * 1024 * 1024)}, headers=headers)
    ).status_code == 413


@pytest.mark.br_115
async def test_test_attachment_and_file_delete_race(client, inbox):
    headers = await teacher(client, inbox, "test-race@example.com")
    uploaded = await client.post(
        f"{BASE}/assignment-files",
        params={"filename": "race.txt"},
        content=b"condition",
        headers={**headers, "content-type": "application/octet-stream"},
    )

    assert uploaded.status_code == 201

    file_id = uploaded.json()["id"]
    created, deleted = await gather(
        client.post(
            TESTS, json={"items": [{"question": {"file_ids": [file_id]}}]}, headers=headers
        ),
        client.delete(f"{BASE}/assignment-files/{file_id}", headers=headers),
    )

    assert (created.status_code, deleted.status_code) in {(201, 409), (404, 204)}

    if created.status_code == 201:
        result = await client.get(f"{TESTS}/{created.json()['id']}/files/{file_id}")

        assert result.status_code == 200 and result.content == b"condition"
        assert (await client.get(TESTS)).json()["items"] == [created.json()]
    else:
        assert (await client.get(TESTS)).json()["items"] == []
        assert created.json()["code"] == "assignment_file_not_found"


@pytest.mark.br_115
async def test_test_migration_preserves_bank_and_refuses_data_loss(cluster):
    account_id = uuid4()
    assignment_id = uuid4()

    async with migrated_schema(cluster, "0019") as database:
        async with AsyncSession(database) as db, db.begin():
            await seed_account(
                db,
                account_id=account_id,
                contact_kind="email",
                contact="migration@example.com",
                password_hash="hash",
                verified_at=datetime.now(UTC),
                role="teacher",
            )
            await db.execute(
                insert(AssignmentRow).values(
                    id=assignment_id,
                    teacher_id=account_id,
                    title="Материал",
                    text="Содержание",
                    links=[],
                    tags=[],
                )
            )

        await migrate(database, "head")
        await check_schema(database)

        from tutorflow.modules.assignments.application.test_contracts import TestDraft
        from tutorflow.modules.assignments.application.tests import TestService
        from tutorflow.modules.assignments.infrastructure.persistence.test_unit_of_work import (
            PostgresTestsUnitOfWork,
        )


        service = TestService(PostgresTestsUnitOfWork(database))
        actor = Actor(account_id, Role.TEACHER, None)

        saved = await service.create_test(actor, TestDraft())

        with pytest.raises(ValueError, match="Откат потеряет"):
            await migrate(database, "0019", downgrade=True)

        assert (await service.get_test(actor, saved.id)) == saved

        async with AsyncSession(database) as db:
            assert (
                await db.scalar(
                    select(AssignmentRow.title).where(AssignmentRow.id == assignment_id)
                )
                == "Материал"
            )

        await service.delete_test(actor, saved.id)
        await migrate(database, "0019", downgrade=True)

        async with AsyncSession(database) as db:
            assert await db.scalar(select(AssignmentRow.id)) == assignment_id
