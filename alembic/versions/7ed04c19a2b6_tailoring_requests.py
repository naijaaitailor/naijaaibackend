"""add tailoring requests and status history"""
from alembic import op
import sqlalchemy as sa

revision = "7ed04c19a2b6"
down_revision = "9c71f2a4d6e8"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tailoring_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_number", sa.String(32), nullable=False, unique=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("tailor_id", sa.Integer(), sa.ForeignKey("tailors.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="SET NULL")),
        sa.Column("variant_id", sa.Integer(), sa.ForeignKey("product_variants.id", ondelete="SET NULL")),
        sa.Column("material_quantity", sa.Integer()),
        sa.Column("design_image_url", sa.String(1000)),
        sa.Column("measurement_id", sa.Integer(), sa.ForeignKey("measurements.id", ondelete="SET NULL")),
        sa.Column("instructions", sa.Text()),
        sa.Column("delivery_address", sa.Text(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_tailoring_requests_request_number", "tailoring_requests", ["request_number"])
    op.create_index("ix_tailoring_requests_customer_id", "tailoring_requests", ["customer_id"])
    op.create_index("ix_tailoring_requests_tailor_id", "tailoring_requests", ["tailor_id"])
    op.create_index("ix_tailoring_requests_status", "tailoring_requests", ["status"])
    op.create_table(
        "tailoring_request_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("tailoring_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("note", sa.Text()),
    )
    op.create_index("ix_tailoring_request_events_request_id", "tailoring_request_events", ["request_id"])


def downgrade():
    op.drop_index("ix_tailoring_request_events_request_id", table_name="tailoring_request_events")
    op.drop_table("tailoring_request_events")
    op.drop_index("ix_tailoring_requests_status", table_name="tailoring_requests")
    op.drop_index("ix_tailoring_requests_tailor_id", table_name="tailoring_requests")
    op.drop_index("ix_tailoring_requests_customer_id", table_name="tailoring_requests")
    op.drop_index("ix_tailoring_requests_request_number", table_name="tailoring_requests")
    op.drop_table("tailoring_requests")
