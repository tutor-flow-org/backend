"""Воспроизводимые локальные замеры CPU, event loop и изолированной PostgreSQL."""

import argparse
import asyncio
import json
import logging
import os
import platform
import subprocess
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import UUID

from sqlalchemy import event

from tests.identity_testkit import IDENTITY_SECRET, PASSWORD, Inbox
from tests.postgres_testkit import migrated_schema, postgres_cluster
from tests.students_testkit import card, client_for, teacher
from tutorflow.bootstrap import build_services
from tutorflow.modules.assignments.infrastructure.validation import validate_file
from tutorflow.modules.identity.security import ArgonPasswords, PasswordHashingSettings
from tutorflow.modules.scheduling.domain.availability import (
    AvailabilityAudience,
    AvailabilityPublication,
    BookingMode,
    BusyInterval,
    TimeWindow,
    available_slots,
)
from tutorflow.modules.scheduling.domain.values import LessonPrice


START = datetime(2027, 1, 1, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
INTERVAL = 0.005


def slot_workload(count: int, *, overlapping: bool = False) -> Callable[[], int]:
    end = START + 1000 * MINUTE
    publication = AvailabilityPublication(
        UUID(int=1),
        UUID(int=2),
        (TimeWindow(START, end),),
        "UTC",
        1,
        1,
        0,
        LessonPrice(Decimal(100)),
        BookingMode.INSTANT,
        AvailabilityAudience(),
    )
    origin = START if overlapping else START + timedelta(days=2)
    busy = tuple(
        BusyInterval(origin + index * 2 * MINUTE, origin + (index * 2 + 1) * MINUTE)
        for index in range(count)
    )


    def run() -> int:
        return len(available_slots(publication, START, end, START - MINUTE, busy, 1000))


    return run


def timed(operation: Callable[[], object], repeats: int) -> dict[str, object]:
    operation()

    samples = []

    for _ in range(repeats):
        start = perf_counter()
        result = operation()

        samples.append((perf_counter() - start) * 1000)

    return {"median_ms": median(samples), "samples_ms": samples, "result": result}


async def loop_lag(operation: Callable[[], Awaitable[object]]) -> dict[str, float]:
    delays: list[float] = []


    async def monitor() -> None:
        previous = perf_counter()

        while True:
            await asyncio.sleep(INTERVAL)

            now = perf_counter()

            delays.append(max(0.0, now - previous - INTERVAL) * 1000)

            previous = now


    task = asyncio.create_task(monitor())

    try:
        await asyncio.sleep(4 * INTERVAL)

        start = perf_counter()

        await operation()

        elapsed = (perf_counter() - start) * 1000

        await asyncio.sleep(5 * INTERVAL)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    return {"wall_ms": elapsed, "max_extra_loop_lag_ms": max(delays, default=0.0)}


async def cpu_benchmarks(repeats: int) -> dict[str, object]:
    workloads: dict[str, object] = {
        f"slots_1000_busy_{count}_disjoint": timed(slot_workload(count), repeats)
        for count in (0, 100, 1000)
    }
    workloads["slots_1000_busy_100_overlap"] = timed(slot_workload(100, overlapping=True), repeats)
    slots = slot_workload(1000)
    data = b"a" * (5 * 1024 * 1024)
    hasher = ArgonPasswords(
        PasswordHashingSettings(
            _env_file=None,
            memory_kib=19 * 1024,
            time_cost=2,
            parallelism=1,
            max_concurrent=2,
            wait_timeout_seconds=1,
        )
    )


    async def direct() -> int:
        return slots()


    async def threaded() -> int:
        return await asyncio.to_thread(slots)


    async def validate() -> str:
        return await asyncio.to_thread(validate_file, "test.txt", "text/plain", data)


    async def hash_password() -> None:
        await hasher.hash(PASSWORD)


    for name, operation in (
        ("slots_direct", direct),
        ("slots_thread", threaded),
        ("txt_5mib_thread", validate),
        ("argon_hash", hash_password),
    ):
        workloads[name] = [await loop_lag(operation) for _ in range(repeats)]

    return workloads


async def postgres_benchmarks(repeats: int) -> list[dict[str, object]]:
    if os.environ.get("TEST_IDENTITY_DATABASE_URL"):
        raise SystemExit("Для benchmark удалите TEST_IDENTITY_DATABASE_URL: нужна отдельная БД.")

    logging.disable(logging.CRITICAL)

    rows: list[dict[str, object]] = []

    async with postgres_cluster() as cluster:
        async with migrated_schema(cluster) as engine:
            inbox = Inbox()
            services = await build_services(engine, IDENTITY_SECRET, inbox, secure_cookie=True)
            executions = 0
            sql_ms: list[float] = []
            checkout_ms: list[float] = []


            @event.listens_for(engine.sync_engine, "before_cursor_execute")
            def before_cursor(conn, cursor, statement, parameters, context, executemany):
                nonlocal executions

                executions += 1
                context.benchmark_started = perf_counter()


            @event.listens_for(engine.sync_engine, "after_cursor_execute")
            def after_cursor(conn, cursor, statement, parameters, context, executemany):
                sql_ms.append((perf_counter() - context.benchmark_started) * 1000)


            @event.listens_for(engine.sync_engine, "checkout")
            def checkout(connection, record, proxy):
                record.info["benchmark_started"] = perf_counter()


            @event.listens_for(engine.sync_engine, "checkin")
            def checkin(connection, record):
                start = record.info.pop("benchmark_started", None)

                if start is not None:
                    checkout_ms.append((perf_counter() - start) * 1000)


            async def measure(name: str, operation: Callable[[], Awaitable[object]]) -> None:
                nonlocal executions

                executions = 0

                sql_ms.clear()
                checkout_ms.clear()

                start = perf_counter()

                await operation()
                rows.append(
                    {
                        "case": name,
                        "wall_ms": (perf_counter() - start) * 1000,
                        "sql_executions": executions,
                        "sql_cumulative_ms": sum(sql_ms),
                        "max_connection_checkout_ms": max(checkout_ms, default=0.0),
                    }
                )


            async def series_case(iteration: int, count: int) -> None:
                async with client_for(services) as client:
                    headers = await teacher(
                        client, inbox, f"benchmark-{iteration}-{count}@example.com"
                    )
                    student = await card(client, headers)
                    now = datetime.now(UTC)
                    params = {
                        "from": now.isoformat(),
                        "to": (now + timedelta(days=85)).isoformat(),
                        "limit": 100,
                    }


                    async def create() -> None:
                        response = await client.post(
                            "/api/v1/lesson-series",
                            headers=headers,
                            json={
                                "recurrence": {"frequency": "daily", "count": count},
                                "lesson": {
                                    "starts_at": (now + timedelta(days=2)).isoformat(),
                                    "participants": [
                                        {"card_id": student["id"], "price": {"amount": "100"}}
                                    ],
                                },
                            },
                        )

                        if response.status_code != 201:
                            raise RuntimeError(f"series status: {response.status_code}")


                    async def read() -> None:
                        response = await client.get("/api/v1/lessons", params=params)

                        if response.status_code != 200 or len(response.json()["items"]) != count:
                            raise RuntimeError(f"calendar status/count: {response.status_code}")


                    async def concurrent() -> None:
                        await asyncio.gather(*(read() for _ in range(10)))


                    await measure(f"series_create_{count}", create)
                    await measure(f"calendar_read_{count}", read)
                    await measure(f"calendar_warm_{count}", read)

                    if count == 80:
                        await measure("calendar_same_teacher_10", concurrent)


            async def assignments_case(iteration: int, count: int) -> None:
                async with client_for(services) as client:
                    headers = await teacher(
                        client, inbox, f"benchmark-work-{iteration}-{count}@example.com"
                    )
                    cards = [await card(client, headers) for _ in range(count)]
                    upload = await client.post(
                        "/api/v1/assignment-files",
                        headers={**headers, "content-type": "text/plain"},
                        params={"filename": "task.txt"},
                        content=b"work",
                    )

                    upload.raise_for_status()

                    file_id = upload.json()["id"]
                    collection_ids = []

                    for index in range(min(count, 30)):
                        response = await client.post(
                            "/api/v1/assignment-collections",
                            headers=headers,
                            json={"title": f"Collection {index}"},
                        )

                        response.raise_for_status()
                        collection_ids.append(response.json()["id"])


                    async def bank() -> None:
                        response = await client.post(
                            "/api/v1/assignments",
                            headers=headers,
                            json={
                                "text": "Материал",
                                "file_ids": [file_id],
                                "collection_ids": collection_ids,
                            },
                        )

                        response.raise_for_status()

                        if set(response.json()["collection_ids"]) != set(collection_ids):
                            raise RuntimeError("assignment collection count")


                    async def assign() -> None:
                        response = await client.post(
                            "/api/v1/works",
                            headers=headers,
                            json={
                                "card_ids": [item["id"] for item in cards],
                                "items": [
                                    {"material": {"text": f"Task {index}", "file_ids": [file_id]}}
                                    for index in range(5)
                                ],
                            },
                        )

                        response.raise_for_status()

                        if len(response.json()["works"]) != count:
                            raise RuntimeError("work recipient count")


                    await measure(f"assignment_collections_{len(collection_ids)}", bank)
                    await measure(f"assignment_recipients_{count}_items_5", assign)


            for iteration in range(repeats):
                for count in (3, 30, 80):
                    await series_case(iteration, count)
                    await assignments_case(iteration, count)

    return rows


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--postgres", action="store_true")
    parser.add_argument("--output", type=Path)

    args = parser.parse_args()

    if args.repeats < 1:
        parser.error("--repeats должен быть положительным")

    metadata = {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], text=True)),
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "repeats": args.repeats,
        "packages": {
            name: version(name)
            for name in ("sqlalchemy", "psycopg", "pydantic", "fastapi", "argon2-cffi")
        },
    }
    report = {"metadata": metadata, "cpu": await cpu_benchmarks(args.repeats)}

    if args.postgres:
        report["postgres"] = await postgres_benchmarks(args.repeats)

    output = json.dumps(report, ensure_ascii=False, indent=2)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    asyncio.run(main())
