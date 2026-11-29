"""seller applications, product variants and admin audit trail

Revision ID: f31a26b7c904
Revises: c2f71e39a4b8
"""
from alembic import op
import sqlalchemy as sa

revision = "f31a26b7c904"
down_revision = "c2f71e39a4b8"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("seller_applications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("business_name", sa.String(180), nullable=False), sa.Column("full_name", sa.String(180), nullable=False),
        sa.Column("email", sa.String(255)), sa.Column("phone_number", sa.String(20), nullable=False),
        sa.Column("description", sa.Text()), sa.Column("business_address", sa.Text(), nullable=False),
        sa.Column("state", sa.String(100), nullable=False), sa.Column("lga", sa.String(100), nullable=False),
        sa.Column("category", sa.String(100), nullable=False), sa.Column("logo_url", sa.String(1000)),
        sa.Column("documents", sa.JSON(), nullable=False), sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("review_reason", sa.Text()), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_seller_applications_user_id", "seller_applications", ["user_id"])
    op.create_index("ix_seller_applications_status", "seller_applications", ["status"])
    op.create_table("product_variants",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False), sa.Column("sku", sa.String(100), unique=True),
        sa.Column("attributes", sa.JSON(), nullable=False), sa.Column("price", sa.Numeric(12, 2)),
        sa.Column("stock_quantity", sa.Integer(), nullable=False, server_default="0"), sa.Column("image_url", sa.String(1000)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_product_variants_product_id", "product_variants", ["product_id"])
    with op.batch_alter_table("order_items") as batch:
        batch.add_column(sa.Column("variant_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_order_items_variant_id_product_variants", "product_variants", ["variant_id"], ["id"], ondelete="SET NULL")
    op.create_table("seller_audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("admin_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("seller_application_id", sa.Integer(), sa.ForeignKey("seller_applications.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(40), nullable=False), sa.Column("note", sa.Text()))

def downgrade():
    with op.batch_alter_table("order_items") as batch:
        batch.drop_constraint("fk_order_items_variant_id_product_variants", type_="foreignkey")
        batch.drop_column("variant_id")
    op.drop_table("seller_audit_logs")
    op.drop_index("ix_product_variants_product_id", table_name="product_variants")
    op.drop_table("product_variants")
    op.drop_index("ix_seller_applications_status", table_name="seller_applications")
    op.drop_index("ix_seller_applications_user_id", table_name="seller_applications")
    op.drop_table("seller_applications")
