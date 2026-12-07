"""Add administrator configured delivery price components."""
from alembic import op
import sqlalchemy as sa

revision = "8a3c5e7f1b92"
down_revision = "7f2b4d9e6a10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tailoring_price_rules", sa.Column("delivery_min_kobo", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("tailoring_price_rules", sa.Column("delivery_max_kobo", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("tailoring_price_rules", sa.Column("delivery_rate_kobo_per_km", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("tailoring_price_rules", "delivery_rate_kobo_per_km")
    op.drop_column("tailoring_price_rules", "delivery_max_kobo")
    op.drop_column("tailoring_price_rules", "delivery_min_kobo")
