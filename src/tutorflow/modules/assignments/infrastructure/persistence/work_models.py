"""Индивидуальные экземпляры работы, элементы и защищённые ссылки на файлы."""

from datetime import datetime
from typing import NotRequired, TypedDict
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tutorflow.database import Base
from tutorflow.modules.assignments.infrastructure.persistence.test_models import (
    ContentData,
    TestData,
)


class MaterialData(ContentData):
    title: str
    description: str | None


type WorkItemData = MaterialData | TestData


class TestAttemptData(TypedDict):
    normalized_keys: NotRequired[bool]
    student_id: str
    question_order: list[str]
    expires_at: str | None
    answers: dict[str, str | list[int]]
    revision: int
    submitted_at: str | None


class PublishedReviewData(TypedDict):
    comments: NotRequired[dict[str, str]]
    topics: NotRequired[dict[str, str]]
    points: dict[str, int]
    comment: str | None
    published_at: str
    revision: int


class TestReviewData(TypedDict):
    comments: NotRequired[dict[str, str]]
    topics: NotRequired[dict[str, str]]
    manual_points: dict[str, int]
    comment: str | None
    revision: int
    published: PublishedReviewData | None


class WorkRow(Base):
    __tablename__ = "assignments_works"
    __table_args__ = (
        UniqueConstraint("id", "teacher_id", name="uq_work_owner"),
        UniqueConstraint("batch_id", "card_id", name="uq_work_batch_card"),
        ForeignKeyConstraint(
            ["card_id", "teacher_id"],
            ["students_cards.id", "students_cards.teacher_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["lesson_id", "teacher_id"], ["scheduling_lessons.id", "scheduling_lessons.teacher_id"]
        ),
        CheckConstraint("length(trim(title)) > 0", name="ck_work_title"),
        CheckConstraint("due_at IS NULL OR due_at >= opens_at", name="ck_work_deadline"),
        CheckConstraint(
            "cancelled_at IS NULL OR cancelled_at >= created_at", name="ck_work_cancelled_time"
        ),
        Index("ix_work_owner_listing", "teacher_id", "id"),
        Index("ix_work_card_listing", "teacher_id", "card_id", "id"),
        Index("ix_work_lesson_listing", "teacher_id", "lesson_id", "id"),
        Index("ix_work_batch_listing", "teacher_id", "batch_id", "card_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    batch_id: Mapped[UUID] = mapped_column()
    teacher_id: Mapped[UUID] = mapped_column()
    card_id: Mapped[UUID] = mapped_column()
    lesson_id: Mapped[UUID | None] = mapped_column()
    title: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    allow_late: Mapped[bool] = mapped_column(Boolean)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    subject: Mapped[str | None] = mapped_column(String(4000))
    library_only: Mapped[bool] = mapped_column(Boolean, server_default="false")


class WorkItemRow(Base):
    __tablename__ = "assignments_work_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["work_id", "teacher_id"],
            ["assignments_works.id", "assignments_works.teacher_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("work_id", "item_id", "teacher_id", name="uq_work_item_owner"),
        UniqueConstraint("work_id", "position", name="uq_work_item_position"),
        CheckConstraint("position >= 0", name="ck_work_item_position"),
        CheckConstraint("kind IN ('material', 'test')", name="ck_work_item_kind"),
        CheckConstraint(
            "test_attempt IS NULL OR (kind = 'test' AND started_at IS NOT NULL)",
            name="ck_work_item_test_attempt",
        ),
        CheckConstraint(
            "test_review IS NULL OR test_attempt IS NOT NULL", name="ck_work_item_test_review"
        ),
    )
    work_id: Mapped[UUID] = mapped_column(primary_key=True)
    item_id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column()
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10))
    snapshot: Mapped[WorkItemData] = mapped_column(JSONB)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    test_attempt: Mapped[TestAttemptData | None] = mapped_column(JSONB(none_as_null=True))
    paper_pages: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)
    test_review: Mapped[TestReviewData | None] = mapped_column(JSONB(none_as_null=True))


class MaterialMarkRow(Base):
    __tablename__ = "assignments_material_marks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["work_id", "item_id"],
            ["assignments_work_items.work_id", "assignments_work_items.item_id"],
            ondelete="CASCADE",
        ),
        Index("ix_material_mark_student", "student_id", "work_id"),
    )
    work_id: Mapped[UUID] = mapped_column(primary_key=True)
    item_id: Mapped[UUID] = mapped_column(primary_key=True)
    student_id: Mapped[UUID] = mapped_column(
        ForeignKey("identity_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    opened: Mapped[bool] = mapped_column(Boolean)
    favorite: Mapped[bool] = mapped_column(Boolean)


class WorkFileRow(Base):
    __tablename__ = "assignments_work_files"
    __table_args__ = (
        ForeignKeyConstraint(
            ["work_id", "item_id", "teacher_id"],
            [
                "assignments_work_items.work_id",
                "assignments_work_items.item_id",
                "assignments_work_items.teacher_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["file_id", "teacher_id"], ["assignments_files.id", "assignments_files.teacher_id"]
        ),
        Index("ix_work_file_reference", "file_id", "teacher_id"),
    )
    work_id: Mapped[UUID] = mapped_column(primary_key=True)
    item_id: Mapped[UUID] = mapped_column(primary_key=True)
    file_id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column()
