"""Add tailor business coordinates, reviews and quoted pricing."""
from alembic import op
import sqlalchemy as sa

revision = "3b7c9d5e2f11"
down_revision = "2a6b8c4d1e90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tailors", sa.Column("business_latitude", sa.Float(), nullable=True))
    op.add_column("tailors", sa.Column("business_longitude", sa.Float(), nullable=True))
    op.create_table("tailor_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("tailor_id", sa.Integer(), sa.ForeignKey("tailors.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tailoring_request_id", sa.Integer(), sa.ForeignKey("tailoring_requests.id", ondelete="SET NULL")),
        sa.Column("rating", sa.Integer(), nullable=False), sa.Column("body", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("customer_id", "tailor_id", "tailoring_request_id", name="uq_tailor_review_customer_request"))
    op.create_index("ix_tailor_reviews_customer_id", "tailor_reviews", ["customer_id"])
    op.create_index("ix_tailor_reviews_tailor_id", "tailor_reviews", ["tailor_id"])
    op.create_table("tailoring_price_rules",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("state", sa.String(100), nullable=False, server_default="*"),
        sa.Column("garment_type", sa.String(100), nullable=False), sa.Column("material_type", sa.String(100), nullable=False),
        sa.Column("complexity", sa.String(40), nullable=False), sa.Column("labor_min_kobo", sa.Integer(), nullable=False),
        sa.Column("labor_max_kobo", sa.Integer(), nullable=False), sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("state", "garment_type", "material_type", "complexity", name="uq_tailoring_price_rule"))
    op.create_table("tailoring_quotations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tailoring_request_id", sa.Integer(), sa.ForeignKey("tailoring_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False), sa.Column("amount_kobo", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="NGN"), sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("note", sa.Text()), sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("responded_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_tailoring_quotations_tailoring_request_id", "tailoring_quotations", ["tailoring_request_id"])


def downgrade() -> None:
    op.drop_index("ix_tailoring_quotations_tailoring_request_id", table_name="tailoring_quotations")
    op.drop_table("tailoring_quotations")
    op.drop_table("tailoring_price_rules")
    op.drop_index("ix_tailor_reviews_tailor_id", table_name="tailor_reviews")
    op.drop_index("ix_tailor_reviews_customer_id", table_name="tailor_reviews")
    op.drop_table("tailor_reviews")
    op.drop_column("tailors", "business_longitude")
    op.drop_column("tailors", "business_latitude")
