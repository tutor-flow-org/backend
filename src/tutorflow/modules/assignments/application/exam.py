"""Частичная подборка без долговременного хранения внешнего каталога."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ExamQuestion:
    code: str
    text: str


@dataclass(frozen=True)
class ExamPage:
    items: tuple[ExamQuestion, ...]
    next_page: int | None
