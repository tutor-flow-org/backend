"""HTTP-граница личного банка преподавателя и загрузки материалов."""

from collections.abc import Awaitable, Callable
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from tutorflow.modules.assignments.application.services.assignments import AssignmentService
from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.domain.values import (
    DEFAULT_PAGE_SIZE,
    FILENAME_MAX_LENGTH,
    TAG_MAX_LENGTH,
    TITLE_MAX_LENGTH,
)
from tutorflow.modules.assignments.presentation.http.schemas import (
    AssignmentCreate,
    AssignmentPatch,
    AssignmentView,
    CollectionInput,
    CollectionView,
    FileView,
    Page,
    PageSize,
)
from tutorflow.modules.identity.public import Actor
from tutorflow.shared.presentation.http import RequestAccess, require_json


async def file_body(request: Request, maximum: int) -> bytes:
    body = bytearray()

    async for chunk in request.stream():
        if len(body) + len(chunk) > maximum:
            raise AssignmentError("invalid_assignment_file")

        body.extend(chunk)

    return bytes(body)


def assignments_router(
    get_service: Callable[[Request], Awaitable[AssignmentService]], teacher: RequestAccess[Actor]
) -> APIRouter:
    router = APIRouter(tags=["Задания"])


    @router.post("/assignments", status_code=201)
    async def create(
        command: AssignmentCreate,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> AssignmentView:
        require_json(request)

        return AssignmentView.from_overview(await service.create(actor, command.to_draft()))


    @router.get("/assignments")
    async def list_assignments(
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[AssignmentService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
        q: Annotated[str | None, Query(max_length=TITLE_MAX_LENGTH)] = None,
        tag: Annotated[str | None, Query(max_length=TAG_MAX_LENGTH)] = None,
        collection_id: UUID | None = None,
    ) -> Page[AssignmentView]:
        rows = await service.list_assignments(actor, after_id, limit, q, tag, collection_id)

        return Page(
            items=[AssignmentView.from_overview(row) for row in rows[:limit]],
            next_after=rows[limit - 1].assignment.id if len(rows) > limit else None,
        )


    @router.get("/assignments/{assignment_id}")
    async def get(
        assignment_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> AssignmentView:
        return AssignmentView.from_overview(await service.get(actor, assignment_id))


    @router.patch("/assignments/{assignment_id}")
    async def update(
        assignment_id: UUID,
        command: AssignmentPatch,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> AssignmentView:
        require_json(request)

        return AssignmentView.from_overview(
            await service.update(actor, assignment_id, command.model_dump(exclude_unset=True))
        )


    @router.delete("/assignments/{assignment_id}", status_code=204)
    async def delete(
        assignment_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> None:
        await service.delete(actor, assignment_id)


    @router.post("/assignment-collections", status_code=201)
    async def create_collection(
        command: CollectionInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> CollectionView:
        require_json(request)

        return CollectionView.from_collection(await service.create_collection(actor, command.title))


    @router.get("/assignment-collections")
    async def list_collections(
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[AssignmentService, Depends(get_service)],
        limit: PageSize = DEFAULT_PAGE_SIZE,
        after_id: UUID | None = None,
    ) -> Page[CollectionView]:
        rows = await service.list_collections(actor, after_id, limit)

        return Page(
            items=[CollectionView.from_collection(row) for row in rows[:limit]],
            next_after=rows[limit - 1].id if len(rows) > limit else None,
        )


    @router.get("/assignment-collections/{collection_id}")
    async def get_collection(
        collection_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> CollectionView:
        return CollectionView.from_collection(await service.get_collection(actor, collection_id))


    @router.patch("/assignment-collections/{collection_id}")
    async def update_collection(
        collection_id: UUID,
        command: CollectionInput,
        request: Request,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> CollectionView:
        require_json(request)

        return CollectionView.from_collection(
            await service.update_collection(actor, collection_id, command.title)
        )


    @router.delete("/assignment-collections/{collection_id}", status_code=204)
    async def delete_collection(
        collection_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> None:
        await service.delete_collection(actor, collection_id)


    @router.post(
        "/assignment-files",
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            }
        },
    )
    async def upload(
        request: Request,
        response: Response,
        filename: Annotated[str, Query(min_length=1, max_length=FILENAME_MAX_LENGTH)],
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> FileView:
        body = await file_body(request, service.policy.max_file_bytes)
        content_type = request.headers.get("content-type", "application/octet-stream")
        response.headers["Cache-Control"] = "no-store"

        return FileView.from_file(await service.upload(actor, filename, content_type, body))


    @router.get(
        "/assignments/{assignment_id}/files/{file_id}",
        response_class=Response,
        responses={
            200: {
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                }
            }
        },
    )
    async def download(
        assignment_id: UUID,
        file_id: UUID,
        actor: Annotated[Actor, Depends(teacher.read)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> Response:
        result = await service.download(actor, assignment_id, file_id)
        encoded_filename = quote(result.file.filename, safe="")

        return Response(
            result.data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )


    @router.delete("/assignment-files/{file_id}", status_code=204)
    async def delete_file(
        file_id: UUID,
        actor: Annotated[Actor, Depends(teacher.write)],
        service: Annotated[AssignmentService, Depends(get_service)],
    ) -> None:
        await service.delete_file(actor, file_id)


    return router
