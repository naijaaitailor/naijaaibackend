"""add granular administrator roles

Revision ID: d1f6a9c3b420
Revises: b2c6e8f1a403
"""
from alembic import op
import sqlalchemy as sa


revision = "d1f6a9c3b420"
down_revision = "b2c6e8f1a403"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("admin_role", sa.String(length=32), nullable=True))
    op.create_index("ix_users_admin_role", "users", ["admin_role"])
    # Existing binary administrators retain broad day-to-day administrator
    # access, but the new ability to manage administrator identities is not
    # granted to every legacy account. One account is elevated only after its
    # owner re-verifies their existing password with the bootstrap CLI.
    op.execute("UPDATE users SET admin_role = 'operations_admin' WHERE is_admin = TRUE")


def downgrade() -> None:
    op.drop_index("ix_users_admin_role", table_name="users")
    op.drop_column("users", "admin_role")
