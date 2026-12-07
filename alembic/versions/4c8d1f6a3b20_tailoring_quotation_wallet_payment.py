"""Record accepted tailoring quotation wallet payment state."""
from alembic import op
import sqlalchemy as sa

revision = "4c8d1f6a3b20"
down_revision = "3b7c9d5e2f11"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tailoring_requests", sa.Column("payment_status", sa.String(length=24), server_default="pending", nullable=False))
    op.add_column("tailoring_requests", sa.Column("payment_amount_kobo", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("tailoring_requests", "payment_amount_kobo")
    op.drop_column("tailoring_requests", "payment_status")
