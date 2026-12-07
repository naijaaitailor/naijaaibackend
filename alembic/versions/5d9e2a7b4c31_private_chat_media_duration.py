"""Add recorded media duration to private chat attachments."""
from alembic import op
import sqlalchemy as sa

revision = "5d9e2a7b4c31"
down_revision = "4c8d1f6a3b20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("message_attachments", sa.Column("duration_ms", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("message_attachments", "duration_ms")
