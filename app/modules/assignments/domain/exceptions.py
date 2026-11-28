"""Ошибки управления личным банком заданий."""

class AssignmentError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
