"""Проверки банка заданий, закрытого хранения и миграции PostgreSQL."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.identity_testkit import seed_account
from tests.postgres_testkit import check_schema, migrate, migrated_schema
from tests.students_testkit import card, client_for, invitation, signup, teacher
from tutorflow.modules.assignments.application.bank import AssignmentService
from tutorflow.modules.assignments.application.contracts import AssignmentDraft, AssignmentOverview
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.policies import AssignmentPolicy
from tutorflow.modules.assignments.domain.values import MaterialContent
from tutorflow.modules.assignments.infrastructure.persistence.models import (
    AssignmentFileRow,
    AssignmentRow,
    FileRow,
)
from tutorflow.modules.assignments.infrastructure.persistence.unit_of_work import (
    PostgresAssignmentsUnitOfWork,
)
from tutorflow.modules.assignments.infrastructure.settings import AssignmentSettings
from tutorflow.modules.assignments.infrastructure.validation import SafeFileValidator, validate_file
from tutorflow.modules.identity import Actor, Role
from tutorflow.modules.identity.models import AccountModel


pytestmark = pytest.mark.anyio
BASE = "/api/v1"


async def create_assignment(client, headers, **values):
    result = await client.post(f"{BASE}/assignments", json=values, headers=headers)

    assert result.status_code == 201, result.text

    return result.json()


async def create_collection(client, headers, title):
    result = await client.post(
        f"{BASE}/assignment-collections", json={"title": title}, headers=headers
    )

    assert result.status_code == 201, result.text

    return result.json()["id"]


async def upload(client, headers, filename, data, media_type="application/octet-stream"):
    return await client.post(
        f"{BASE}/assignment-files",
        params={"filename": filename},
        content=data,
        headers={**headers, "content-type": media_type},
    )


@pytest.mark.br_101
@pytest.mark.br_103
@pytest.mark.br_108
async def test_bank_search_collection_membership_and_delete(client, inbox):
    headers = await teacher(client, inbox, "bank@example.com")
    first_collection = await create_collection(client, headers, "Алгебра")
    second_collection = await create_collection(client, headers, "Повторение")
    item = await create_assignment(
        client,
        headers,
        text="  **Уравнения**\n\n  $x^2=4$",
        tags=[" Школа ", "школа"],
        collection_ids=[first_collection, second_collection],
    )
    other = await create_assignment(
        client, headers, title="Геометрия", links=["https://example.com/tasks"]
    )

    assert item["title"] == "**Уравнения** $x^2=4$"
    assert item["text"] == "  **Уравнения**\n\n  $x^2=4$"
    assert item["tags"] == ["школа"]
    assert set(item["collection_ids"]) == {first_collection, second_collection}
    assert other["tags"] == [] and other["collection_ids"] == []

    first_page = (await client.get(f"{BASE}/assignments", params={"limit": 1})).json()
    second_page = (
        await client.get(
            f"{BASE}/assignments", params={"limit": 1, "after_id": first_page["next_after"]}
        )
    ).json()

    assert len(first_page["items"]) == len(second_page["items"]) == 1
    assert {first_page["items"][0]["id"], second_page["items"][0]["id"]} == {
        item["id"],
        other["id"],
    }
    assert second_page["next_after"] is None

    for params in ({"q": "УРАВНЕНИЯ"}, {"tag": "ШКОЛА"}, {"collection_id": second_collection}):
        page = await client.get(f"{BASE}/assignments", params=params)

        assert page.status_code == 200 and [row["id"] for row in page.json()["items"]] == [
            item["id"]
        ]

    assert (await client.get(f"{BASE}/assignments", params={"q": "%"})).json()["items"] == []

    renamed = await client.patch(
        f"{BASE}/assignment-collections/{second_collection}",
        json={"title": "Повторить"},
        headers=headers,
    )

    assert renamed.status_code == 200 and renamed.json()["title"] == "Повторить"
    assert (await client.get(f"{BASE}/assignment-collections/{second_collection}")).json()[
        "title"
    ] == "Повторить"

    collections_page = (
        await client.get(f"{BASE}/assignment-collections", params={"limit": 1})
    ).json()

    assert len(collections_page["items"]) == 1 and collections_page["next_after"] is not None
    assert (
        await client.delete(f"{BASE}/assignment-collections/{first_collection}", headers=headers)
    ).status_code == 204

    current = (await client.get(f"{BASE}/assignments/{item['id']}")).json()

    assert current["collection_ids"] == [second_collection]

    updated = await client.patch(
        f"{BASE}/assignments/{item['id']}",
        json={"title": "Новая версия", "description": "Описание", "tags": []},
        headers=headers,
    )

    assert updated.status_code == 200 and updated.json()["title"] == "Новая версия"
    assert updated.json()["description"] == "Описание" and updated.json()["text"] == item["text"]
    assert updated.json()["tags"] == []
    assert (
        await client.delete(f"{BASE}/assignments/{item['id']}", headers=headers)
    ).status_code == 204
    assert (await client.get(f"{BASE}/assignments/{item['id']}")).status_code == 404
    assert (
        await client.get(f"{BASE}/assignment-collections/{second_collection}")
    ).status_code == 200


@pytest.mark.br_102
@pytest.mark.br_109
async def test_files_are_private_immutable_and_downloadable_only_through_attachment(
    client, inbox, services
):
    headers = await teacher(client, inbox, "materials@example.com")
    data = b"A plain text document\n"
    first = await upload(client, headers, "условие.txt", data, "text/plain")
    second = await upload(
        client, headers, "figure.png", b"\x89PNG\r\n\x1a\nimage payload", "image/png"
    )

    assert first.status_code == second.status_code == 201

    first_file, second_file = first.json(), second.json()
    item = await create_assignment(
        client,
        headers,
        file_ids=[first_file["id"], second_file["id"]],
        links=["https://example.org/help"],
    )
    empty = await create_assignment(client, headers, text="Другое задание")
    download_path = f"{BASE}/assignments/{item['id']}/files/{first_file['id']}"

    assert item["title"] == "условие.txt" and item["files"] == [first_file, second_file]

    downloaded = await client.get(download_path)

    assert downloaded.status_code == 200 and downloaded.content == data
    assert downloaded.headers["content-type"] == "application/octet-stream"
    assert downloaded.headers["content-disposition"].startswith("attachment; filename*=UTF-8''")
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert downloaded.headers["cache-control"] == "no-store"
    assert (
        await client.get(f"{BASE}/assignments/{empty['id']}/files/{first_file['id']}")
    ).status_code == 404
    assert (
        await client.delete(f"{BASE}/assignment-files/{first_file['id']}", headers=headers)
    ).status_code == 409

    async with client_for(services) as stranger:
        stranger_headers = await teacher(stranger, inbox, "stranger@example.com")

        assert (await stranger.get(download_path)).status_code == 404
        assert (
            await stranger.post(
                f"{BASE}/assignments",
                json={"file_ids": [first_file["id"]]},
                headers=stranger_headers,
            )
        ).status_code == 404
        assert (
            await stranger.delete(
                f"{BASE}/assignment-files/{first_file['id']}", headers=stranger_headers
            )
        ).status_code == 404

    reused = await create_assignment(client, headers, file_ids=[first_file["id"]])
    updated = await client.patch(
        f"{BASE}/assignments/{item['id']}", json={"file_ids": [second_file["id"]]}, headers=headers
    )

    assert updated.status_code == 200 and updated.json()["files"] == [second_file]
    assert (await client.get(download_path)).status_code == 404
    assert (
        await client.get(f"{BASE}/assignments/{reused['id']}/files/{first_file['id']}")
    ).content == data
    assert (
        await client.delete(f"{BASE}/assignments/{reused['id']}", headers=headers)
    ).status_code == 204
    assert (
        await client.delete(f"{BASE}/assignment-files/{first_file['id']}", headers=headers)
    ).status_code == 204
    assert (
        await client.post(
            f"{BASE}/assignments", json={"file_ids": [first_file["id"]]}, headers=headers
        )
    ).status_code == 404


@pytest.mark.br_109
async def test_bank_owner_role_and_csrf(client, inbox, services):
    assert (await client.get(f"{BASE}/assignments")).status_code == 401

    headers = await teacher(client, inbox, "owner@example.com")
    collection_id = await create_collection(client, headers, "Личное")
    item = await create_assignment(client, headers, text="Условие", collection_ids=[collection_id])
    item_url = f"{BASE}/assignments/{item['id']}"
    collection_url = f"{BASE}/assignment-collections/{collection_id}"

    assert (await client.post(f"{BASE}/assignments", json={"text": "CSRF"})).status_code == 403
    assert (await upload(client, {}, "a.txt", b"data", "text/plain")).status_code == 403

    async with client_for(services) as stranger:
        stranger_headers = await teacher(stranger, inbox, "another@example.com")

        assert (await stranger.get(f"{BASE}/assignments")).json()["items"] == []
        assert (await stranger.get(f"{BASE}/assignment-collections")).json()["items"] == []

        for url in (item_url, collection_url):
            assert (await stranger.get(url)).status_code == 404
            assert (
                await stranger.patch(url, json={"title": "чужое"}, headers=stranger_headers)
            ).status_code == 404
            assert (await stranger.delete(url, headers=stranger_headers)).status_code == 404

        own_collection = await create_collection(stranger, stranger_headers, "Своя")
        rejected = await stranger.post(
            f"{BASE}/assignments",
            json={"text": "own", "collection_ids": [own_collection, collection_id]},
            headers=stranger_headers,
        )

        assert rejected.status_code == 404
        assert rejected.json()["code"] == "assignment_collection_not_found"
        assert (await stranger.get(f"{BASE}/assignments")).json()["items"] == []
        assert (
            await stranger.get(f"{BASE}/assignments", params={"collection_id": collection_id})
        ).status_code == 404

    student_card = await card(client, headers)
    token = await invitation(client, headers, student_card["id"])

    async with client_for(services) as student:
        student_headers = await signup(student, inbox, token, "student@example.com")

        assert (await student.get(f"{BASE}/assignments")).status_code == 403
        assert (await student.get(item_url)).status_code == 403
        assert (
            await student.post(
                f"{BASE}/assignments", json={"text": "student"}, headers=student_headers
            )
        ).status_code == 403


@pytest.mark.br_102
async def test_invalid_material_and_unsafe_uploads(client, inbox):
    headers = await teacher(client, inbox, "invalid@example.com")

    for values in (
        {},
        {"text": " \n "},
        {"links": ["javascript:alert(1)"]},
        {"links": ["file:///etc/passwd"]},
        {"links": ["https://user:pass@example.com"]},
        {"tags": ["x"], "text": "\u0000"},
    ):
        response = await client.post(f"{BASE}/assignments", json=values, headers=headers)

        assert response.status_code == 422, response.text

    for filename, data, kind in (
        ("test.html", b"<html>", "text/html"),
        ("test.svg", b"<svg>", "image/svg+xml"),
        ("../data.txt", b"text", "text/plain"),
        ("broken.png", b"not an image", "image/png"),
        ("secret.txt", b"\x00", "text/plain"),
        ("empty.txt", b"", "text/plain"),
    ):
        response = await upload(client, headers, filename, data, kind)

        assert response.status_code == 422, response.text

    assert (await client.get(f"{BASE}/assignments")).json()["items"] == []

    item = await create_assignment(client, headers, text="Текст")
    response = await client.patch(
        f"{BASE}/assignments/{item['id']}", json={"text": ""}, headers=headers
    )

    assert response.status_code == 422
    assert (await client.get(f"{BASE}/assignments/{item['id']}")).json()["text"] == "Текст"


@pytest.mark.br_102
async def test_upload_uses_configured_limit_without_relaxing_json_limit(
    services, inbox, monkeypatch
):
    monkeypatch.setenv("TUTORFLOW_ASSIGNMENTS_POLICY__MAX_FILE_BYTES", "70000")
    monkeypatch.setenv("TUTORFLOW_HTTP_MAX_REQUEST_BODY_BYTES", "65536")

    policy = AssignmentSettings().policy
    service = AssignmentService(services.assignments.persistence, policy, SafeFileValidator())

    async with client_for(replace(services, assignments=service)) as client:
        headers = await teacher(client, inbox, "limits@example.com")
        data = b"x" * policy.max_file_bytes
        accepted = await upload(client, headers, "large.txt", data, "text/plain")
        rejected = await upload(client, headers, "too-large.txt", data + b"x", "text/plain")

        assert accepted.status_code == 201 and accepted.json()["size"] == len(data)
        assert rejected.status_code == 413 and rejected.json()["code"] == "request_too_large"

        item = await create_assignment(client, headers, file_ids=[accepted.json()["id"]])
        downloaded = await client.get(
            f"{BASE}/assignments/{item['id']}/files/{accepted.json()['id']}"
        )

        assert downloaded.content == data
        assert (
            await client.post(
                f"{BASE}/assignments", json={"text": "x" * len(data)}, headers=headers
            )
        ).status_code == 413


@pytest.mark.br_102
async def test_content_and_file_validation_without_database():
    with pytest.raises(AssignmentError, match="invalid_assignment"):
        MaterialContent(links=("https://example.org/a b",))

    for name, data, expected in (
        ("document.pdf", b"%PDF-1.7\n", "application/pdf"),
        ("image.jpg", b"\xff\xd8\xffimage", "image/jpeg"),
        ("image.webp", b"RIFF1234WEBPdata", "image/webp"),
        ("image.gif", b"GIF89aimage", "image/gif"),
        ("file.csv", b"a,b\n1,2", "text/csv"),
    ):
        assert validate_file(name, "application/octet-stream", data) == expected

    for extension, main in (
        ("docx", "word/document.xml"),
        ("xlsx", "xl/workbook.xml"),
        ("pptx", "ppt/presentation.xml"),
    ):
        archive = BytesIO()

        with ZipFile(archive, "w") as package:
            package.writestr("[Content_Types].xml", "<Types/>")
            package.writestr(main, "<document/>")

        assert validate_file(
            f"file.{extension}", "application/octet-stream", archive.getvalue()
        ).startswith("application/vnd.openxmlformats")

    archive = BytesIO()

    with ZipFile(archive, "w") as package:
        package.writestr("[Content_Types].xml", "<Types/>")
        package.writestr("word/document.xml", "<document/>")
        package.writestr("word/vbaProject.bin", "macro")

    with pytest.raises(AssignmentError, match="invalid_assignment_file"):
        validate_file("macro.docx", "application/octet-stream", archive.getvalue())

    with pytest.raises(AssignmentError, match="invalid_assignment_file"):
        validate_file("image.png", "text/html", b"\x89PNG\r\n\x1a\n")


@pytest.mark.br_102
@pytest.mark.br_109
async def test_file_attachment_and_deletion_race(database):
    teacher_id = uuid4()

    async with AsyncSession(database) as db, db.begin():
        await seed_account(
            db,
            account_id=teacher_id,
            contact_kind="email",
            contact="race@example.com",
            password_hash="hash",
            verified_at=datetime.now(UTC),
            role="teacher",
        )

    actor = Actor(teacher_id, Role.TEACHER, None)
    service = AssignmentService(
        PostgresAssignmentsUnitOfWork(database),
        AssignmentPolicy(max_file_bytes=8),
        SafeFileValidator(),
    )

    with pytest.raises(AssignmentError, match="invalid_assignment_file"):
        await service.upload(actor, "big.txt", "text/plain", b"123456789")

    file = await service.upload(actor, "task.txt", "text/plain", b"12345678")
    created, deleted = await asyncio.gather(
        service.create(actor, AssignmentDraft(file_ids=(file.id,))),
        service.delete_file(actor, file.id),
        return_exceptions=True,
    )

    if isinstance(created, AssignmentError):
        assert created.code == "assignment_file_not_found" and deleted is None

        async with AsyncSession(database) as db:
            assert await db.get(FileRow, file.id) is None
            assert (await db.scalars(select(AssignmentRow.id))).all() == []
    else:
        assert isinstance(created, AssignmentOverview)
        assert isinstance(deleted, AssignmentError) and deleted.code == "assignment_file_in_use"
        assert (await service.download(actor, created.assignment.id, file.id)).data == b"12345678"


@pytest.mark.br_101
@pytest.mark.br_109
async def test_migration_and_storage_owner_constraints(cluster):
    owner, stranger = uuid4(), uuid4()

    async with migrated_schema(cluster, "0018") as database:
        async with AsyncSession(database) as db, db.begin():
            for teacher_id in (owner, stranger):
                await seed_account(
                    db,
                    account_id=teacher_id,
                    contact_kind="email",
                    contact=f"{teacher_id}@example.com",
                    password_hash="preserved",
                    verified_at=datetime.now(UTC),
                    role="teacher",
                )

        await migrate(database, "head")
        await check_schema(database)

        async with AsyncSession(database) as db:
            account = await db.get(AccountModel, owner)

            assert account is not None and account.password_hash == "preserved"

        await migrate(database, "0018", downgrade=True)
        await migrate(database, "head")

        service = AssignmentService(
            PostgresAssignmentsUnitOfWork(database), AssignmentPolicy(), SafeFileValidator()
        )
        item = await service.create(Actor(owner, Role.TEACHER, None), AssignmentDraft(text="own"))
        foreign_file = await service.upload(
            Actor(stranger, Role.TEACHER, None), "a.txt", "text/plain", b"file"
        )

        with pytest.raises(IntegrityError, match="assignments_bank_files_file_id_teacher_id_fkey"):
            async with AsyncSession(database) as db, db.begin():
                await db.execute(
                    insert(AssignmentFileRow).values(
                        assignment_id=item.assignment.id,
                        teacher_id=owner,
                        file_id=foreign_file.id,
                        position=0,
                    )
                )

        with pytest.raises(ValueError, match="Откат потеряет данные"):
            await migrate(database, "0018", downgrade=True)

        await check_schema(database)

        async with AsyncSession(database) as db:
            assert (await db.scalar(select(AssignmentRow.id))) == item.assignment.id
            assert (await db.scalar(select(FileRow.id))) == foreign_file.id
