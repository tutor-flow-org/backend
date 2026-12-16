"""Одна попытка выполнения на экземпляр выданного теста."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

TABLE = "assignments_work_items"
ATTEMPT_CHECK = "ck_work_item_test_attempt"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("test_attempt", postgresql.JSONB(none_as_null=True)))
    op.create_check_constraint(
        ATTEMPT_CHECK, TABLE, "test_attempt IS NULL OR (kind = 'test' AND started_at IS NOT NULL)"
    )


def downgrade() -> None:
    op.drop_constraint(ATTEMPT_CHECK, TABLE, type_="check")
    op.drop_column(TABLE, "test_attempt")
