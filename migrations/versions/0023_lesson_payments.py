"""Ручные записи об оплатах отдельных участников занятия."""

import sqlalchemy as sa
from alembic import op


revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scheduling_lesson_payments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "lesson_id",
            sa.Uuid(),
            sa.ForeignKey("scheduling_lessons.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("card_id", sa.Uuid(), nullable=False),
        sa.Column("participant_name", sa.String(120), nullable=False),
        sa.Column("received", sa.Numeric(12, 2), nullable=False),
        sa.UniqueConstraint("lesson_id", "card_id", name="uq_lesson_payment_participant"),
        sa.CheckConstraint(
            "received > 0 AND received <> 'NaN'::numeric", name="ck_lesson_payment_amount"
        ),
    )


def downgrade() -> None:
    op.drop_table("scheduling_lesson_payments")
