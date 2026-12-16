"""Внешняя ссылка для отдельного занятия."""

import sqlalchemy as sa
from alembic import op


revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

TABLE = "scheduling_lessons"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("meeting_url", sa.String(2048)))


def downgrade() -> None:
    op.drop_column(TABLE, "meeting_url")
