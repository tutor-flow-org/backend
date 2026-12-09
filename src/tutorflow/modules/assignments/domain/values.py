"""Ограниченные значения содержимого учебных материалов."""

from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

from tutorflow.modules.assignments.domain.exceptions import AssignmentError


TITLE_MAX_LENGTH = 120
DESCRIPTION_MAX_LENGTH = 4000
TEXT_MAX_LENGTH = 100_000
TAG_MAX_LENGTH = 60
MAX_TAGS = 30
MAX_LINKS = 20
MAX_FILES = 20
MAX_COLLECTIONS = 30
LINK_MAX_LENGTH = 2048
FILENAME_MAX_LENGTH = 255
DEFAULT_PAGE_SIZE = 30
MAX_PAGE_SIZE = 100


def clean_text(value: str, maximum: int, *, required: bool = False) -> str:
    value = value.strip()

    if len(value) > maximum or "\x00" in value or (required and not value):
        raise AssignmentError("invalid_assignment")

    return value


def normalize_tag(value: str) -> str:
    tag = clean_text(value, TAG_MAX_LENGTH, required=True).casefold()

    if len(tag) > TAG_MAX_LENGTH or any(not char.isprintable() for char in tag):
        raise AssignmentError("invalid_assignment")

    return tag


def normalize_tags(values: tuple[str, ...]) -> tuple[str, ...]:
    if len(values) > MAX_TAGS:
        raise AssignmentError("invalid_assignment")

    return tuple(dict.fromkeys(normalize_tag(value) for value in values))


def unique_ids(values: tuple[UUID, ...], limit: int) -> tuple[UUID, ...]:
    if len(values) > limit or len(set(values)) != len(values):
        raise AssignmentError("invalid_assignment")

    return values


def validate_link(value: str) -> str:
    value = clean_text(value, LINK_MAX_LENGTH, required=True)

    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise AssignmentError("invalid_assignment") from None

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port == 0
        or any(char.isspace() or not char.isprintable() or char == "\\" for char in value)
    ):
        raise AssignmentError("invalid_assignment")

    return value


@dataclass(frozen=True)
class MaterialContent:
    text: str = ""
    links: tuple[str, ...] = ()
    file_ids: tuple[UUID, ...] = ()

    def __post_init__(self) -> None:
        if len(self.text) > TEXT_MAX_LENGTH or "\x00" in self.text:
            raise AssignmentError("invalid_assignment")

        text = self.text if self.text.strip() else ""

        if len(self.links) > MAX_LINKS:
            raise AssignmentError("invalid_assignment")

        links = tuple(dict.fromkeys(validate_link(link) for link in self.links))
        file_ids = unique_ids(self.file_ids, MAX_FILES)

        if not text and not links and not file_ids:
            raise AssignmentError("invalid_assignment")

        object.__setattr__(self, "text", text)
        object.__setattr__(self, "links", links)
        object.__setattr__(self, "file_ids", file_ids)
