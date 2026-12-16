"""Черновик и опубликованный результат проверки теста."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

TABLE = "assignments_work_items"
REVIEW_CHECK = "ck_work_item_test_review"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("test_review", postgresql.JSONB(none_as_null=True)))
    op.create_check_constraint(
        REVIEW_CHECK, TABLE, "test_review IS NULL OR test_attempt IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_constraint(REVIEW_CHECK, TABLE, type_="check")
    op.drop_column(TABLE, "test_review")
