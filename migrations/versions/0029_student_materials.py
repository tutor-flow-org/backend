"""Предмет выдачи и личные отметки ученика в материалах."""

import sqlalchemy as sa
from alembic import op


revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assignments_material_marks",
        sa.Column("work_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("student_id", sa.Uuid(), nullable=False),
        sa.Column("opened", sa.Boolean(), nullable=False),
        sa.Column("favorite", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["student_id"], ["identity_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["work_id", "item_id"],
            ["assignments_work_items.work_id", "assignments_work_items.item_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("work_id", "item_id", "student_id"),
    )
    op.create_index(
        "ix_material_mark_student", "assignments_material_marks", ["student_id", "work_id"]
    )
    op.add_column("assignments_works", sa.Column("subject", sa.String(length=4000), nullable=True))
    op.add_column(
        "assignments_works",
        sa.Column("library_only", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("assignments_works", "library_only")
    op.drop_column("assignments_works", "subject")
    op.drop_index("ix_material_mark_student", table_name="assignments_material_marks")
    op.drop_table("assignments_material_marks")
