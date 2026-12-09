"""Проверки UTF-8 и управляющих символов в текстовых вложениях."""

import pytest

from tutorflow.modules.assignments.infrastructure.validation import matches_file_type


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"", True),
        (b"\xef\xbb\xbf", True),
        (b"\r\n\t", True),
        (b"hello", True),
        ("Привет\nмир".encode(), True),
        ("a\u00a0b".encode(), False),
        (b"a\0b", False),
        (b"\xff", False),
        (b"\x1b", False),
        ("a\u2028b".encode(), False),
        ("a\u200db".encode(), False),
        ("a\U0001f600b".encode(), True),
    ],
)
def test_text_fast_path_keeps_character_policy(data: bytes, expected: bool):
    assert matches_file_type(data, ".txt") == expected
    assert matches_file_type(data, ".csv") == expected


def test_cancelled_upload_keeps_worker_slot_until_validation_finishes(monkeypatch):
    import asyncio
    from threading import Event

    from tutorflow.modules.assignments.domain.exceptions import AssignmentError
    from tutorflow.modules.assignments.infrastructure import validation


    entered = Event()
    release = Event()


    def slow_validation(*args):
        entered.set()

        if not release.wait(15):
            raise RuntimeError("Тест не освободил поток")

        return "text/plain"


    async def run():
        validator = validation.SafeFileValidator(max_concurrent=1, wait_timeout=0.5)
        first = asyncio.create_task(validator.validate("a.txt", "text/plain", b"a"))

        try:
            assert await asyncio.to_thread(entered.wait, 5)

            first.cancel()

            with pytest.raises(asyncio.CancelledError):
                await first

            with pytest.raises(AssignmentError) as error:
                await validator.validate("b.txt", "text/plain", b"b")

            assert error.value.code == "assignment_busy"
            release.set()

            assert await validator.validate("c.txt", "text/plain", b"c") == "text/plain"
        finally:
            release.set()
            await asyncio.gather(first, return_exceptions=True)
            await validator.aclose()


    monkeypatch.setattr(validation, "validate_file", slow_validation)
    asyncio.run(run())
