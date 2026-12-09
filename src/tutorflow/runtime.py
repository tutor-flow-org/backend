"""Ограниченный запуск блокирующих вычислений и владение задачами."""

import asyncio
from collections.abc import Callable
from math import isfinite


class WorkerBusy(Exception):
    """Вычислитель занят или завершает работу."""


class BoundedWorker:
    def __init__(self, limit: int, wait_timeout: float) -> None:
        if limit < 1 or not isfinite(wait_timeout) or wait_timeout <= 0:
            raise ValueError("Недопустимый лимит фоновых вычислений")

        self._slots = asyncio.Semaphore(limit)
        self._wait_timeout = wait_timeout
        self._jobs: set[asyncio.Task[object]] = set()
        self._closed = False

    async def run[T](self, operation: Callable[[], T]) -> T:
        if self._closed:
            raise WorkerBusy

        try:
            async with asyncio.timeout(self._wait_timeout):
                await self._slots.acquire()
        except TimeoutError:
            raise WorkerBusy from None

        if self._closed:
            self._slots.release()

            raise WorkerBusy

        job = asyncio.create_task(asyncio.to_thread(operation))

        self._jobs.add(job)
        job.add_done_callback(self._finished)

        return await asyncio.shield(job)

    def _finished(self, job: asyncio.Task[object]) -> None:
        self._jobs.discard(job)
        self._slots.release()

        if not job.cancelled():
            job.exception()

    async def aclose(self) -> None:
        self._closed = True

        await asyncio.gather(*(asyncio.shield(job) for job in self._jobs), return_exceptions=True)
