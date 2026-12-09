"""Таблицы личного банка и закрытого файлового хранилища."""

from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tutorflow.shared.infrastructure.database import metadata


class AssignmentsBase(DeclarativeBase):
    metadata = metadata


class AssignmentRow(AssignmentsBase):
    __tablename__ = "assignments_bank"
    __table_args__ = (
        UniqueConstraint("id", "teacher_id", name="uq_assignment_owner"),
        CheckConstraint("length(trim(title)) > 0", name="ck_assignment_title"),
        Index("ix_assignment_listing", "teacher_id", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column(ForeignKey("identity_accounts.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(4000))
    text: Mapped[str] = mapped_column(Text)
    links: Mapped[list[str]] = mapped_column(ARRAY(String(2048)))
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(60)))


class CollectionRow(AssignmentsBase):
    __tablename__ = "assignments_collections"
    __table_args__ = (
        UniqueConstraint("id", "teacher_id", name="uq_assignment_collection_owner"),
        CheckConstraint("length(trim(title)) > 0", name="ck_assignment_collection_title"),
        Index("ix_assignment_collection_listing", "teacher_id", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column(ForeignKey("identity_accounts.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(120))


class FileRow(AssignmentsBase):
    __tablename__ = "assignments_files"
    __table_args__ = (
        UniqueConstraint("id", "teacher_id", name="uq_assignment_file_owner"),
        CheckConstraint("size > 0 AND size = octet_length(data)", name="ck_assignment_file_size"),
        Index("ix_assignment_file_owner", "teacher_id", "id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column(ForeignKey("identity_accounts.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(128))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class AssignmentFileRow(AssignmentsBase):
    __tablename__ = "assignments_bank_files"
    __table_args__ = (
        ForeignKeyConstraint(
            ["assignment_id", "teacher_id"],
            ["assignments_bank.id", "assignments_bank.teacher_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["file_id", "teacher_id"], ["assignments_files.id", "assignments_files.teacher_id"]
        ),
        UniqueConstraint("assignment_id", "position", name="uq_assignment_file_position"),
        CheckConstraint("position >= 0", name="ck_assignment_file_position"),
        Index("ix_assignment_file_reference", "file_id", "teacher_id"),
    )
    assignment_id: Mapped[UUID] = mapped_column(primary_key=True)
    file_id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column()
    position: Mapped[int] = mapped_column(Integer)


class AssignmentCollectionRow(AssignmentsBase):
    __tablename__ = "assignments_bank_collections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["assignment_id", "teacher_id"],
            ["assignments_bank.id", "assignments_bank.teacher_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["collection_id", "teacher_id"],
            ["assignments_collections.id", "assignments_collections.teacher_id"],
            ondelete="CASCADE",
        ),
        Index("ix_assignment_collection_reference", "collection_id", "teacher_id", "assignment_id"),
    )
    assignment_id: Mapped[UUID] = mapped_column(primary_key=True)
    collection_id: Mapped[UUID] = mapped_column(primary_key=True)
    teacher_id: Mapped[UUID] = mapped_column()
