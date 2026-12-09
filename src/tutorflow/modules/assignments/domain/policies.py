"""Настраиваемые ограничения файлов личного банка."""

from dataclasses import dataclass


DEFAULT_MAX_FILE_BYTES = 5 * 1024 * 1024
HARD_MAX_FILE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class AssignmentPolicy:
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES

    def __post_init__(self) -> None:
        if not 1 <= self.max_file_bytes <= HARD_MAX_FILE_BYTES:
            raise ValueError("Недопустимый размер файла задания")
