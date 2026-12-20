"""HTTP-конструктор вопросов и интерактивных тестов преподавателя."""

from collections.abc import Awaitable, Callable
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from tutorflow.http.request import RequestAccess, require_json
from tutorflow.modules.assignments.application.contracts import Download
from tutorflow.modules.assignments.application.exam import ExamPage
from tutorflow.modules.assignments.application.tests import TestService
from tutorflow.modules.assignments.domain.values import (
    DEFAULT_PAGE_SIZE,
    TAG_MAX_LENGTH,
    TITLE_MAX_LENGTH,
)
from tutorflow.modules.assignments.presentation.http.schemas import Page, PageSize
from tutorflow.modules.assignments.presentation.http.test_schemas import (
    BankMetadata,
    BankQuestionView,
    QuestionInput,
    TestInput,
    TestPreview,
    TestView,
)
from tutorflow.modules.identity import Actor


def attachment(download: Download) -> Response:
    filename = quote(download.file.filename, safe="")

    return Response(
        download.data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-Assignment-Media-Type": download.file.media_type,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


def tests_router(
    get_service: Callable[[Request], Awaitable[TestService]], teacher: RequestAccess[Actor]
) -> APIRouter:
    router = APIRouter(tags=["Интерактивные тесты"])


    @router.get("/assignment-exams/russian")
    async def russian_exam(
        number: Annotated[int, Query(ge=1, le=27)],
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[TestService, Depends(get_service)],
        response: Response,
        page: Annotated[int, Query(ge=0, le=49)] = 0,
    ) -> ExamPage:
        response.headers["Cache-Control"] = "private, no-store"

        return await service.exam_page(actor, number, page)


    @router.post("/assignment-questions", status_code=201)
    async def create_question(
        command: QuestionInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> BankQuestionView:
        require_json(request)

        return BankQuestionView.from_question(
            await service.create_question(actor, command.to_draft())
        )


    @router.get("/assignment-questions")
    async def list_questions(
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[TestService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
        q: Annotated[str | None, Query(max_length=TITLE_MAX_LENGTH)] = None,
        tag: Annotated[str | None, Query(max_length=TAG_MAX_LENGTH)] = None,
        collection_id: UUID | None = None,
    ) -> Page[BankQuestionView]:
        rows = await service.list_questions(actor, after_id, limit, q, tag, collection_id)

        return Page(
            items=[BankQuestionView.from_question(row) for row in rows[:limit]],
            next_after=rows[limit - 1].id if len(rows) > limit else None,
        )


    @router.get("/assignment-questions/{question_id}")
    async def get_question(
        question_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> BankQuestionView:
        return BankQuestionView.from_question(await service.get_question(actor, question_id))


    @router.put("/assignment-questions/{question_id}")
    async def update_question(
        question_id: UUID,
        command: QuestionInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> BankQuestionView:
        require_json(request)

        return BankQuestionView.from_question(
            await service.update_question(actor, question_id, command.to_draft())
        )


    @router.post("/assignment-questions/{question_id}/copy", status_code=201)
    async def copy_question(
        question_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> BankQuestionView:
        return BankQuestionView.from_question(await service.copy_question(actor, question_id))


    @router.delete("/assignment-questions/{question_id}", status_code=204)
    async def delete_question(
        question_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> None:
        await service.delete_question(actor, question_id)


    @router.get("/assignment-questions/{question_id}/files/{file_id}", response_class=Response)
    async def question_file(
        question_id: UUID,
        file_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> Response:
        return attachment(await service.download_question(actor, question_id, file_id))


    @router.post("/assignment-tests", status_code=201)
    async def create_test(
        command: TestInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> TestView:
        require_json(request)

        return TestView.from_test(await service.create_test(actor, command.to_draft()))


    @router.get("/assignment-tests")
    async def list_tests(
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[TestService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
        q: Annotated[str | None, Query(max_length=TITLE_MAX_LENGTH)] = None,
    ) -> Page[TestView]:
        rows = await service.list_tests(actor, after_id, limit, q)

        return Page(
            items=[TestView.from_test(row) for row in rows[:limit]],
            next_after=rows[limit - 1].id if len(rows) > limit else None,
        )


    @router.get("/assignment-tests/{test_id}")
    async def get_test(
        test_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> TestView:
        return TestView.from_test(await service.get_test(actor, test_id))


    @router.put("/assignment-tests/{test_id}")
    async def update_test(
        test_id: UUID,
        command: TestInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> TestView:
        require_json(request)

        return TestView.from_test(await service.update_test(actor, test_id, command.to_draft()))


    @router.post("/assignment-tests/{test_id}/items/{item_id}/bank", status_code=201)
    async def save_item_to_bank(
        test_id: UUID,
        item_id: UUID,
        command: BankMetadata,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> BankQuestionView:
        require_json(request)

        return BankQuestionView.from_question(
            await service.save_item_to_bank(
                actor, test_id, item_id, command.title, command.tags, command.collection_ids
            )
        )


    @router.get("/assignment-tests/{test_id}/preview")
    async def preview(
        test_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[TestService, Depends(get_service)],
        test_version: Annotated[str | None, Query(pattern="^[a-f0-9]{64}$")] = None,
    ) -> TestPreview:
        test = await service.get_test(actor, test_id)

        test.require_version(test_version)

        return TestPreview.from_test(test)


    @router.post("/assignment-tests/{test_id}/copy", status_code=201)
    async def copy_test(
        test_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> TestView:
        return TestView.from_test(await service.copy_test(actor, test_id))


    @router.delete("/assignment-tests/{test_id}", status_code=204)
    async def delete_test(
        test_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> None:
        await service.delete_test(actor, test_id)


    @router.get("/assignment-tests/{test_id}/files/{file_id}", response_class=Response)
    async def test_file(
        test_id: UUID,
        file_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[TestService, Depends(get_service)],
    ) -> Response:
        return attachment(await service.download_test(actor, test_id, file_id))


    return router
