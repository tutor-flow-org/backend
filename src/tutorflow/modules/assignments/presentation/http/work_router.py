"""HTTP-маршруты назначения и индивидуальной учебной истории."""

from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response

from tutorflow.http.request import RequestAccess, require_json
from tutorflow.modules.assignments.application.study import Suggestion
from tutorflow.modules.assignments.application.work import WorkService
from tutorflow.modules.assignments.domain.values import DEFAULT_PAGE_SIZE
from tutorflow.modules.assignments.presentation.http.schemas import Page, PageSize
from tutorflow.modules.assignments.presentation.http.test_router import attachment
from tutorflow.modules.assignments.presentation.http.test_schemas import QuestionView
from tutorflow.modules.assignments.presentation.http.work_schemas import (
    AdultWorkResults,
    CorrectionInput,
    DeadlineInput,
    LessonRecipientView,
    MaterialMarkInput,
    PaperInput,
    PreparationInput,
    ReviewQueueWork,
    SavedMaterialView,
    StudentWorkDetail,
    StudentWorkSummary,
    Targets,
    TeacherWorkDetail,
    TeacherWorkSummary,
    TestAnswerInput,
    TestAttemptRevision,
    TestAttemptView,
    TestReviewInput,
    TestReviewView,
    WorkBatchView,
    WorkCancelView,
    WorkChangeView,
    WorkInput,
)
from tutorflow.modules.identity import Actor


def work_router(
    get_service: Callable[[Request], Awaitable[WorkService]],
    teacher: RequestAccess[Actor],
    student: RequestAccess[Actor],
    adult: RequestAccess[Actor],
) -> APIRouter:
    router = APIRouter(tags=["Учебные работы"])


    @router.post("/assignment-agent/prepare")
    async def prepare(
        command: PreparationInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> list[QuestionView]:
        require_json(request)

        specs = await service.prepare(
            actor,
            command.mode,
            command.assignment_ids,
            command.original.to_spec() if command.original else None,
        )

        return [QuestionView.from_spec(uuid4(), spec) for spec in specs]


    @router.post("/works/{work_id}/items/{item_id}/suggestions")
    async def suggest(
        work_id: UUID,
        item_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> list[Suggestion]:
        return await service.suggest(actor, work_id, item_id)


    @router.get("/works/{work_id}/items/{item_id}/pages")
    async def pages(
        work_id: UUID,
        item_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> list[str]:
        return await service.pages(actor, work_id, item_id)


    @router.post("/paper-submissions")
    async def submit_paper(
        command: PaperInput,
        request: Request,
        actor: Annotated[Actor, Depends(student.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> TestAttemptView:
        require_json(request)

        return TestAttemptView.from_progress(
            await service.submit_paper(
                actor,
                command.card_id,
                command.work_id,
                command.item_id,
                command.pages,
                command.paper_version,
            )
        )


    @router.post("/works", status_code=201)
    async def create(
        command: WorkInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> WorkBatchView:
        require_json(request)

        return WorkBatchView.from_works(await service.create(actor, command.to_draft()))


    @router.get("/lessons/{lesson_id}/assignment-recipients")
    async def recipients(
        lesson_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> list[LessonRecipientView]:
        return [
            LessonRecipientView.model_validate(row)
            for row in await service.lesson_recipients(actor, lesson_id)
        ]


    @router.get("/works")
    async def list_works(
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[WorkService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
        card_id: UUID | None = None,
        lesson_id: UUID | None = None,
        batch_id: UUID | None = None,
    ) -> Page[TeacherWorkSummary]:
        rows = await service.list_teacher(actor, after_id, limit, card_id, lesson_id, batch_id)
        now = service.clock()

        return Page(
            items=[
                TeacherWorkSummary.with_progress(row, now, include_questions=card_id is not None)
                for row in rows[:limit]
            ],
            next_after=rows[limit - 1].id if len(rows) > limit else None,
        )


    @router.get("/works/{work_id}")
    async def detail(
        work_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> TeacherWorkDetail:
        return TeacherWorkDetail.from_detail(await service.teacher_detail(actor, work_id))


    @router.get("/work-reviews")
    async def review_queue(
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[WorkService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
        pending: bool = True,
    ) -> Page[ReviewQueueWork]:
        rows = await service.review_queue(actor, after_id, limit, pending)
        now = service.clock()

        return Page(
            items=[ReviewQueueWork.for_review(row, now, pending) for row in rows[:limit]],
            next_after=rows[limit - 1].id if len(rows) > limit else None,
        )


    @router.put("/works/{work_id}/items/{item_id}/review")
    async def save_review(
        work_id: UUID,
        item_id: UUID,
        command: TestReviewInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> TestReviewView:
        require_json(request)

        item = await service.save_review(actor, work_id, item_id, command.to_draft())
        review = TestReviewView.from_item(item)

        assert review is not None

        return review


    @router.get("/me/students/{card_id}/work-results")
    async def adult_results(
        card_id: UUID,
        actor: Annotated[Actor, Depends(adult.read)],
        service: Annotated[WorkService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
    ) -> Page[AdultWorkResults]:
        rows = await service.adult_results(actor, card_id, after_id, limit)

        return Page(
            items=[AdultWorkResults.from_work(row) for row in rows[:limit]],
            next_after=rows[limit - 1].id if len(rows) > limit else None,
        )


    @router.patch("/work-batches/{batch_id}/deadline")
    async def deadline(
        batch_id: UUID,
        command: DeadlineInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> WorkChangeView:
        require_json(request)

        return WorkChangeView.model_validate(
            await service.update_deadline(
                actor, batch_id, command.due_at, command.allow_late, command.card_ids
            )
        )


    @router.patch("/work-batches/{batch_id}/items/{item_id}")
    async def correct(
        batch_id: UUID,
        item_id: UUID,
        command: CorrectionInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> WorkChangeView:
        require_json(request)

        return WorkChangeView.model_validate(
            await service.correct(
                actor, batch_id, item_id, command.source.to_source(), command.card_ids
            )
        )


    @router.post("/work-batches/{batch_id}/cancel")
    async def cancel(
        batch_id: UUID,
        command: Targets,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> WorkCancelView:
        require_json(request)

        return WorkCancelView.model_validate(
            await service.cancel(actor, batch_id, command.card_ids)
        )


    @router.post("/works/{work_id}/items/{item_id}/save-to-bank", status_code=201)
    async def save_history(
        work_id: UUID,
        item_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> SavedMaterialView:
        return SavedMaterialView.model_validate(
            await service.save_history_item(actor, work_id, item_id)
        )


    @router.get("/works/{work_id}/items/{item_id}/files/{file_id}", response_class=Response)
    async def teacher_file(
        work_id: UUID,
        item_id: UUID,
        file_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> Response:
        return attachment(await service.download(actor, work_id, item_id, file_id))


    @router.get("/me/teachers/{card_id}/works")
    async def student_list(
        card_id: UUID,
        actor: Annotated[Actor, Depends(student.read)],
        service: Annotated[WorkService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
    ) -> Page[StudentWorkSummary]:
        rows = await service.list_student(actor, card_id, after_id, limit)

        return Page(
            items=[StudentWorkSummary.from_detail(row) for row in rows[:limit]],
            next_after=rows[limit - 1].work.id if len(rows) > limit else None,
        )


    @router.get("/me/teachers/{card_id}/works/{work_id}")
    async def student_detail(
        card_id: UUID,
        work_id: UUID,
        actor: Annotated[Actor, Depends(student.read)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> StudentWorkDetail:
        return StudentWorkDetail.from_detail(await service.student_detail(actor, card_id, work_id))


    @router.put("/me/teachers/{card_id}/works/{work_id}/items/{item_id}/library", status_code=204)
    async def mark_material(
        card_id: UUID,
        work_id: UUID,
        item_id: UUID,
        command: MaterialMarkInput,
        request: Request,
        actor: Annotated[Actor, Depends(student.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> Response:
        require_json(request)
        await service.mark_material(
            actor, card_id, work_id, item_id, command.opened, command.favorite
        )

        return Response(status_code=204)


    @router.post("/me/teachers/{card_id}/works/{work_id}/items/{item_id}/test-attempt")
    async def start_test(
        card_id: UUID,
        work_id: UUID,
        item_id: UUID,
        actor: Annotated[Actor, Depends(student.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> TestAttemptView:
        return TestAttemptView.from_progress(
            await service.start_test(actor, card_id, work_id, item_id)
        )


    @router.put(
        "/me/teachers/{card_id}/works/{work_id}/items/{item_id}/test-attempt/answers/{question_id}"
    )
    async def save_answer(
        card_id: UUID,
        work_id: UUID,
        item_id: UUID,
        question_id: UUID,
        command: TestAnswerInput,
        request: Request,
        actor: Annotated[Actor, Depends(student.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> TestAttemptView:
        require_json(request)

        return TestAttemptView.from_progress(
            await service.save_test_answer(
                actor, card_id, work_id, item_id, question_id, command.answer, command.revision
            )
        )


    @router.post("/me/teachers/{card_id}/works/{work_id}/items/{item_id}/test-attempt/submit")
    async def submit_test(
        card_id: UUID,
        work_id: UUID,
        item_id: UUID,
        command: TestAttemptRevision,
        request: Request,
        actor: Annotated[Actor, Depends(student.write)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> TestAttemptView:
        require_json(request)

        return TestAttemptView.from_progress(
            await service.submit_test(actor, card_id, work_id, item_id, command.revision)
        )


    @router.get(
        "/me/teachers/{card_id}/works/{work_id}/items/{item_id}/files/{file_id}",
        response_class=Response,
    )
    async def student_file(
        card_id: UUID,
        work_id: UUID,
        item_id: UUID,
        file_id: UUID,
        actor: Annotated[Actor, Depends(student.read)],
        service: Annotated[WorkService, Depends(get_service)],
    ) -> Response:
        return attachment(await service.download(actor, work_id, item_id, file_id, card_id))


    return router
