"""Таблицы банка вопросов, снимков тестов и ссылок на общие файлы."""

from typing import TypedDict, NotRequired
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tutorflow.database import Base


class ContentData(TypedDict):
    text: str
    links: list[str]
    file_ids: list[str]


class QuestionData(TypedDict):
    content: ContentData | None
    answer_type: str
    options: list[str]
    correct_indices: list[int]
    points: int
    private_note: str | None
    explanation: str | None
    source: NotRequired[str | None]
    topic: NotRequired[str | None]
    criteria: NotRequired[str | None]
    answer_key: NotRequired[str | None]


class TestItemData(TypedDict):
    id: str
    spec: QuestionData


class TestData(TypedDict):
    id: str
    teacher_id: str
    title: str
    items: list[TestItemData]
    time_limit_seconds: int | None
    shuffle: bool
    paper: NotRequired[bool]


class QuestionRow(Base):
    __tablename__ = "assignments_questions"
    __table_args__ = (
        UniqueConstraint("id", "teacher_id", name="uq_question_owner"),
        CheckConstraint("length(trim(title)) > 0", name="ck_question_title"),
        Index("ix_question_listing", "teacher_id", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column(ForeignKey("identity_accounts.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(120))
    spec: Mapped[QuestionData] = mapped_column(JSONB)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(60)))


class InteractiveTestRow(Base):
    __tablename__ = "assignments_tests"
    __table_args__ = (
        UniqueConstraint("id", "teacher_id", name="uq_test_owner"),
        CheckConstraint("length(trim(title)) > 0", name="ck_test_title"),
        CheckConstraint("time_limit_seconds BETWEEN 1 AND 86400", name="ck_test_time_limit"),
        Index("ix_test_listing", "teacher_id", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column(ForeignKey("identity_accounts.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(120))
    items: Mapped[list[TestItemData]] = mapped_column(JSONB)
    time_limit_seconds: Mapped[int | None] = mapped_column(Integer)
    shuffle: Mapped[bool] = mapped_column(Boolean)


class QuestionCollectionRow(Base):
    __tablename__ = "assignments_question_collections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["question_id", "teacher_id"],
            ["assignments_questions.id", "assignments_questions.teacher_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["collection_id", "teacher_id"],
            ["assignments_collections.id", "assignments_collections.teacher_id"],
            ondelete="CASCADE",
        ),
        Index("ix_question_collection_reference", "collection_id", "teacher_id", "question_id"),
    )
    question_id: Mapped[UUID] = mapped_column(primary_key=True)
    collection_id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column()


class QuestionFileRow(Base):
    __tablename__ = "assignments_question_files"
    __table_args__ = (
        ForeignKeyConstraint(
            ["question_id", "teacher_id"],
            ["assignments_questions.id", "assignments_questions.teacher_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["file_id", "teacher_id"],
            ["assignments_files.id", "assignments_files.teacher_id"],
        ),
        Index("ix_question_file_reference", "file_id", "teacher_id"),
    )
    question_id: Mapped[UUID] = mapped_column(primary_key=True)
    file_id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column()


class TestFileRow(Base):
    __tablename__ = "assignments_test_files"
    __table_args__ = (
        ForeignKeyConstraint(
            ["test_id", "teacher_id"],
            ["assignments_tests.id", "assignments_tests.teacher_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["file_id", "teacher_id"],
            ["assignments_files.id", "assignments_files.teacher_id"],
        ),
        Index("ix_test_file_reference", "file_id", "teacher_id"),
    )
    test_id: Mapped[UUID] = mapped_column(primary_key=True)
    file_id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column()
