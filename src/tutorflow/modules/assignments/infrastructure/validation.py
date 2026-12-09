"""Проверка разрешённых типов файлов перед помещением в закрытое хранилище."""

from functools import partial
from io import BytesIO
from pathlib import PurePath
from zipfile import BadZipFile, ZipFile

from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.runtime import BoundedWorker, WorkerBusy


FILE_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain",
    ".csv": "text/csv",
}
OFFICE_PARTS = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml",
}
MAX_ZIP_ENTRIES = 2048
MAX_ZIP_EXPANDED_BYTES = 100 * 1024 * 1024
MAX_CONTENT_TYPES_BYTES = 128 * 1024


def valid_office(data: bytes, suffix: str) -> bool:
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            names = set(archive.namelist())

            if (
                len(entries) > MAX_ZIP_ENTRIES
                or len(entries) != len(names)
                or sum(entry.file_size for entry in entries) > MAX_ZIP_EXPANDED_BYTES
                or any(entry.flag_bits & 1 for entry in entries)
                or any("vbaproject" in name.casefold() for name in names)
                or any(
                    name.startswith("/") or ".." in name.split("/") or "\\" in name
                    for name in names
                )
                or OFFICE_PARTS[suffix] not in names
                or "[Content_Types].xml" not in names
                or archive.getinfo("[Content_Types].xml").file_size > MAX_CONTENT_TYPES_BYTES
            ):
                return False

            content_types = archive.read("[Content_Types].xml").lower()

            return b"macroenabled" not in content_types and b"vbaproject" not in content_types
    except BadZipFile, OSError, RuntimeError, NotImplementedError, ValueError:
        return False


def matches_file_type(data: bytes, suffix: str) -> bool:
    if suffix == ".pdf":
        return data.startswith(b"%PDF-")

    if suffix == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")

    if suffix in {".jpg", ".jpeg"}:
        return data.startswith(b"\xff\xd8\xff")

    if suffix == ".gif":
        return data.startswith((b"GIF87a", b"GIF89a"))

    if suffix == ".webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"

    if suffix in OFFICE_PARTS:
        return valid_office(data, suffix)

    if suffix in {".txt", ".csv"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False

        if text.isprintable():
            return True

        stripped = text.replace("\r", "").replace("\n", "").replace("\t", "")

        return not stripped or stripped.isprintable()

    return False


def validate_file(filename: str, media_type: str, data: bytes) -> str:
    suffix = PurePath(filename).suffix.lower()
    expected = FILE_TYPES.get(suffix)
    supplied = media_type.split(";", 1)[0].strip().lower()

    if (
        expected is None
        or supplied not in {expected, "application/octet-stream"}
        or not matches_file_type(data, suffix)
    ):
        raise AssignmentError("invalid_assignment_file")

    return expected


class SafeFileValidator:
    def __init__(self, max_concurrent: int = 4, wait_timeout: float = 2.0) -> None:
        self.worker = BoundedWorker(max_concurrent, wait_timeout)

    async def validate(self, filename: str, media_type: str, data: bytes) -> str:
        try:
            return await self.worker.run(partial(validate_file, filename, media_type, data))
        except WorkerBusy:
            raise AssignmentError("assignment_busy") from None

    async def aclose(self) -> None:
        await self.worker.aclose()
