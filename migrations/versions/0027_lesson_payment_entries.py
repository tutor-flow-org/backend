"""Отдельные датированные поступления с совместимостью старых записей."""

import sqlalchemy as sa
from alembic import op


revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

TABLE = "scheduling_lesson_payments"
OLD_UNIQUE = "uq_lesson_payment_participant"
LEGACY_INDEX = "uq_lesson_payment_legacy"
PARTICIPANT_INDEX = "ix_lesson_payment_participant"
ENTRY_CHECK = "ck_lesson_payment_entry"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("received_on", sa.Date()))
    op.add_column(TABLE, sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
    op.add_column(
        TABLE, sa.Column("legacy", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.add_column(
        TABLE, sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.drop_constraint(OLD_UNIQUE, TABLE, type_="unique")
    op.create_index(
        LEGACY_INDEX,
        TABLE,
        ["lesson_id", "card_id"],
        unique=True,
        postgresql_where=sa.text("legacy"),
    )
    op.create_index(
        PARTICIPANT_INDEX, TABLE, ["lesson_id", "card_id"], postgresql_where=sa.text("NOT deleted")
    )
    op.create_check_constraint(
        ENTRY_CHECK, TABLE, "revision >= 1 AND (legacy OR received_on IS NOT NULL)"
    )


def downgrade() -> None:
    op.create_unique_constraint(OLD_UNIQUE, TABLE, ["lesson_id", "card_id"])
    op.drop_constraint(ENTRY_CHECK, TABLE, type_="check")
    op.drop_index(PARTICIPANT_INDEX, table_name=TABLE)
    op.drop_index(LEGACY_INDEX, table_name=TABLE)
    op.drop_column(TABLE, "deleted")
    op.drop_column(TABLE, "legacy")
    op.drop_column(TABLE, "revision")
    op.drop_column(TABLE, "received_on")
