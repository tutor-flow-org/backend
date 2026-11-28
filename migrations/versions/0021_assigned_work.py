"""Индивидуальные назначения с независимым содержимым и файлами."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assignments_works",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.Column("card_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid()),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opens_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("allow_late", sa.Boolean(), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("id", "teacher_id", name="uq_work_owner"),
        sa.UniqueConstraint("batch_id", "card_id", name="uq_work_batch_card"),
        sa.ForeignKeyConstraint(
            ["card_id", "teacher_id"],
            ["students_cards.id", "students_cards.teacher_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["lesson_id", "teacher_id"], ["scheduling_lessons.id", "scheduling_lessons.teacher_id"]
        ),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_work_title"),
        sa.CheckConstraint("due_at IS NULL OR due_at >= opens_at", name="ck_work_deadline"),
        sa.CheckConstraint(
            "cancelled_at IS NULL OR cancelled_at >= created_at", name="ck_work_cancelled_time"
        ),
    )
    op.create_index("ix_work_owner_listing", "assignments_works", ["teacher_id", "id"])
    op.create_index("ix_work_card_listing", "assignments_works", ["teacher_id", "card_id", "id"])
    op.create_index(
        "ix_work_lesson_listing", "assignments_works", ["teacher_id", "lesson_id", "id"]
    )
    op.create_index(
        "ix_work_batch_listing", "assignments_works", ["teacher_id", "batch_id", "card_id"]
    )
    op.create_table(
        "assignments_work_items",
        sa.Column("work_id", sa.Uuid(), primary_key=True),
        sa.Column("item_id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["work_id", "teacher_id"],
            ["assignments_works.id", "assignments_works.teacher_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("work_id", "item_id", "teacher_id", name="uq_work_item_owner"),
        sa.UniqueConstraint("work_id", "position", name="uq_work_item_position"),
        sa.CheckConstraint("position >= 0", name="ck_work_item_position"),
        sa.CheckConstraint("kind IN ('material', 'test')", name="ck_work_item_kind"),
    )
    op.create_table(
        "assignments_work_files",
        sa.Column("work_id", sa.Uuid(), primary_key=True),
        sa.Column("item_id", sa.Uuid(), primary_key=True),
        sa.Column("file_id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["work_id", "item_id", "teacher_id"],
            [
                "assignments_work_items.work_id",
                "assignments_work_items.item_id",
                "assignments_work_items.teacher_id",
            ],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["file_id", "teacher_id"], ["assignments_files.id", "assignments_files.teacher_id"]
        ),
    )
    op.create_index("ix_work_file_reference", "assignments_work_files", ["file_id", "teacher_id"])


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM assignments_works)")):
        raise ValueError("Откат потеряет назначенные работы")

    op.drop_table("assignments_work_files")
    op.drop_table("assignments_work_items")
    op.drop_table("assignments_works")
