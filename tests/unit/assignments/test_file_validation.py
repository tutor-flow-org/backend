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
