"""Разделяет коды регистрации и восстановления доступа."""

import sqlalchemy as sa
from alembic import op


revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

TABLE = "identity_registrations"
PRIMARY_KEY = "identity_registrations_pkey"
RESET_SCOPE = "ck_identity_registration_password_reset"


def upgrade() -> None:
    op.add_column(
        TABLE, sa.Column("password_reset", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column(TABLE, sa.Column("reset_account_id", sa.Uuid()))
    op.create_check_constraint(
        RESET_SCOPE,
        TABLE,
        "(NOT password_reset AND reset_account_id IS NULL) "
        "OR (password_reset AND role = 'teacher' AND invitation_id IS NULL)",
    )
    op.drop_constraint(PRIMARY_KEY, TABLE, type_="primary")
    op.create_primary_key(PRIMARY_KEY, TABLE, ["contact_kind", "contact", "password_reset"])


def downgrade() -> None:
    op.execute("DELETE FROM identity_registrations WHERE password_reset")
    op.drop_constraint(PRIMARY_KEY, TABLE, type_="primary")
    op.create_primary_key(PRIMARY_KEY, TABLE, ["contact_kind", "contact"])
    op.drop_constraint(RESET_SCOPE, TABLE, type_="check")
    op.drop_column(TABLE, "reset_account_id")
    op.drop_column(TABLE, "password_reset")
