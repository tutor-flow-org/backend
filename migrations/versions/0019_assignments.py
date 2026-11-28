"""Личный банк, коллекции и неизменяемые закрытые файлы заданий."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assignments_bank",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("description", sa.String(4000)),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("links", postgresql.ARRAY(sa.String(2048)), nullable=False),
        sa.Column("tags", postgresql.ARRAY(sa.String(60)), nullable=False),
        sa.ForeignKeyConstraint(["teacher_id"], ["identity_accounts.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("id", "teacher_id", name="uq_assignment_owner"),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_assignment_title"),
    )
    op.create_index("ix_assignment_listing", "assignments_bank", ["teacher_id", "id"])
    op.create_table(
        "assignments_collections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.ForeignKeyConstraint(["teacher_id"], ["identity_accounts.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("id", "teacher_id", name="uq_assignment_collection_owner"),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_assignment_collection_title"),
    )
    op.create_index(
        "ix_assignment_collection_listing", "assignments_collections", ["teacher_id", "id"]
    )
    op.create_table(
        "assignments_files",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("media_type", sa.String(128), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["teacher_id"], ["identity_accounts.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("id", "teacher_id", name="uq_assignment_file_owner"),
        sa.CheckConstraint(
            "size > 0 AND size = octet_length(data)", name="ck_assignment_file_size"
        ),
    )
    op.create_index("ix_assignment_file_owner", "assignments_files", ["teacher_id", "id"])
    op.create_table(
        "assignments_bank_files",
        sa.Column("assignment_id", sa.Uuid(), primary_key=True),
        sa.Column("file_id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id", "teacher_id"],
            ["assignments_bank.id", "assignments_bank.teacher_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["file_id", "teacher_id"], ["assignments_files.id", "assignments_files.teacher_id"]
        ),
        sa.UniqueConstraint("assignment_id", "position", name="uq_assignment_file_position"),
        sa.CheckConstraint("position >= 0", name="ck_assignment_file_position"),
    )
    op.create_index(
        "ix_assignment_file_reference", "assignments_bank_files", ["file_id", "teacher_id"]
    )
    op.create_table(
        "assignments_bank_collections",
        sa.Column("assignment_id", sa.Uuid(), primary_key=True),
        sa.Column("collection_id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id", "teacher_id"],
            ["assignments_bank.id", "assignments_bank.teacher_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["collection_id", "teacher_id"],
            ["assignments_collections.id", "assignments_collections.teacher_id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_assignment_collection_reference",
        "assignments_bank_collections",
        ["collection_id", "teacher_id", "assignment_id"],
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM assignments_bank) "
            "OR EXISTS (SELECT 1 FROM assignments_files) "
            "OR EXISTS (SELECT 1 FROM assignments_collections)"
        )
    ):
        raise ValueError("Откат потеряет данные личного банка заданий")

    op.drop_table("assignments_bank_collections")
    op.drop_table("assignments_bank_files")
    op.drop_table("assignments_files")
    op.drop_table("assignments_collections")
    op.drop_table("assignments_bank")
