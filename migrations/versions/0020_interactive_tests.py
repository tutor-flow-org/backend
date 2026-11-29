"""Банк вопросов, интерактивные тесты и ссылки на файлы снимков."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assignments_questions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("spec", postgresql.JSONB(), nullable=False),
        sa.Column("tags", postgresql.ARRAY(sa.String(60)), nullable=False),
        sa.ForeignKeyConstraint(["teacher_id"], ["identity_accounts.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("id", "teacher_id", name="uq_question_owner"),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_question_title"),
    )
    op.create_index("ix_question_listing", "assignments_questions", ["teacher_id", "id"])
    op.create_table(
        "assignments_tests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("items", postgresql.JSONB(), nullable=False),
        sa.Column("time_limit_seconds", sa.Integer()),
        sa.Column("shuffle", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["teacher_id"], ["identity_accounts.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("id", "teacher_id", name="uq_test_owner"),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_test_title"),
        sa.CheckConstraint("time_limit_seconds BETWEEN 1 AND 86400", name="ck_test_time_limit"),
    )
    op.create_index("ix_test_listing", "assignments_tests", ["teacher_id", "id"])
    op.create_table(
        "assignments_question_collections",
        sa.Column("question_id", sa.Uuid(), primary_key=True),
        sa.Column("collection_id", sa.Uuid(), primary_key=True),
        sa.Column("teacher_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["question_id", "teacher_id"],
            ["assignments_questions.id", "assignments_questions.teacher_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["collection_id", "teacher_id"],
            ["assignments_collections.id", "assignments_collections.teacher_id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_question_collection_reference",
        "assignments_question_collections",
        ["collection_id", "teacher_id", "question_id"],
    )

    for owner, parent in (("question", "assignments_questions"), ("test", "assignments_tests")):
        table = f"assignments_{owner}_files"
        owner_id = f"{owner}_id"

        op.create_table(
            table,
            sa.Column(owner_id, sa.Uuid(), primary_key=True),
            sa.Column("file_id", sa.Uuid(), primary_key=True),
            sa.Column("teacher_id", sa.Uuid(), nullable=False),
            sa.ForeignKeyConstraint(
                [owner_id, "teacher_id"],
                [f"{parent}.id", f"{parent}.teacher_id"],
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["file_id", "teacher_id"],
                ["assignments_files.id", "assignments_files.teacher_id"],
            ),
        )
        op.create_index(f"ix_{owner}_file_reference", table, ["file_id", "teacher_id"])


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM assignments_questions) "
            "OR EXISTS (SELECT 1 FROM assignments_tests)"
        )
    ):
        raise ValueError("Откат потеряет данные интерактивных тестов")

    op.drop_table("assignments_test_files")
    op.drop_table("assignments_question_files")
    op.drop_table("assignments_question_collections")
    op.drop_table("assignments_tests")
    op.drop_table("assignments_questions")
