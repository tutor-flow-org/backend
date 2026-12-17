"""Страницы решения в порядке сдачи."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("assignments_work_items", sa.Column("paper_pages", JSONB()))


def downgrade() -> None:
    op.drop_column("assignments_work_items", "paper_pages")
