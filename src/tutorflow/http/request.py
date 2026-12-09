"""HTTP-проверки, общие для модулей приложения."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from fastapi import HTTPException, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tutorflow.http.problems import problem_response, request_id


@dataclass(frozen=True)
class RequestAccess[T]:
    read: Callable[[Request], Awaitable[T]]
    write: Callable[[Request], Awaitable[T]]


def request_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def require_json(request: Request) -> None:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()

    if media_type != "application/json":
        raise HTTPException(415, "application_json_required")


class RequestBodyLimit:
    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int,
        route_limits: Mapping[tuple[str, str], int] | None = None,
        route_prefix_limits: Mapping[tuple[str, str], int] | None = None,
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.route_limits = route_limits or {}
        self.route_prefix_limits = route_prefix_limits or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)

            return

        chunks: list[bytes] = []
        size = 0
        method, path = scope["method"], scope["path"]
        maximum = self.route_limits.get((method, path))

        if maximum is None:
            maximum = next(
                (
                    limit
                    for (allowed_method, prefix), limit in self.route_prefix_limits.items()
                    if method == allowed_method and path.startswith(prefix)
                ),
                self.max_bytes,
            )

        while True:
            message = await receive()

            if message["type"] == "http.disconnect":
                return

            chunk = message.get("body", b"")

            size += len(chunk)

            if size > maximum:
                response = problem_response(request_id(Request(scope)), 413, "request_too_large")

                await response(scope, receive, send)

                return

            if chunk:
                chunks.append(chunk)

            if not message.get("more_body", False):
                break

        pending = True
        body = b"".join(chunks)

        chunks.clear()


        async def replay_receive() -> Message:
            nonlocal pending

            if pending:
                pending = False

                return {"type": "http.request", "body": body, "more_body": False}

            return await receive()


        await self.app(scope, replay_receive, send)
