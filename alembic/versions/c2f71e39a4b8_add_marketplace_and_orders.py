"""add marketplace catalog, order workflow and admin flag

Revision ID: c2f71e39a4b8
Revises: ee9acf077217
"""
from alembic import op
import sqlalchemy as sa

revision = "c2f71e39a4b8"
down_revision = "ee9acf077217"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("users", sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table("categories",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("name", sa.String(100), nullable=False),
        sa.Column("slug", sa.String(120), nullable=False), sa.Column("description", sa.Text()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("name"), sa.UniqueConstraint("slug"))
    op.create_index("ix_categories_slug", "categories", ["slug"])
    op.create_table("products",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("seller_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("category_id", sa.Integer(), sa.ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("name", sa.String(180), nullable=False), sa.Column("slug", sa.String(200), nullable=False), sa.Column("description", sa.Text()),
        sa.Column("price", sa.Numeric(12,2), nullable=False), sa.Column("currency", sa.String(3), nullable=False, server_default="NGN"),
        sa.Column("stock_quantity", sa.Integer(), nullable=False, server_default="0"), sa.Column("condition", sa.String(20), nullable=False, server_default="new"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False), sa.UniqueConstraint("slug"))
    for ix, table, col in [("ix_products_seller_id","products","seller_id"),("ix_products_category_id","products","category_id"),("ix_products_name","products","name")]: op.create_index(ix, table, [col])
    op.create_table("product_images", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("image_url", sa.String(1000), nullable=False), sa.Column("alt_text", sa.String(250)), sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_product_images_product_id", "product_images", ["product_id"])
    op.create_table("orders", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("order_number", sa.String(30), nullable=False),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False), sa.Column("seller_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"), sa.Column("subtotal", sa.Numeric(12,2), nullable=False),
        sa.Column("delivery_fee", sa.Numeric(12,2), nullable=False, server_default="0"), sa.Column("total", sa.Numeric(12,2), nullable=False), sa.Column("currency", sa.String(3), nullable=False, server_default="NGN"),
        sa.Column("delivery_address", sa.Text(), nullable=False), sa.Column("customer_note", sa.Text()), sa.Column("requested_measurement_id", sa.Integer(), sa.ForeignKey("measurements.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False), sa.UniqueConstraint("order_number"))
    for ix, table, col in [("ix_orders_order_number","orders","order_number"),("ix_orders_customer_id","orders","customer_id"),("ix_orders_seller_id","orders","seller_id"),("ix_orders_status","orders","status")]: op.create_index(ix, table, [col])
    op.create_table("order_items", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="SET NULL")), sa.Column("product_name", sa.String(180), nullable=False), sa.Column("unit_price", sa.Numeric(12,2), nullable=False), sa.Column("quantity", sa.Integer(), nullable=False))
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])
    op.create_table("order_status_events", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False), sa.Column("status", sa.String(24), nullable=False), sa.Column("note", sa.Text()))
    op.create_index("ix_order_status_events_order_id", "order_status_events", ["order_id"])

def downgrade():
    op.drop_index("ix_order_status_events_order_id", table_name="order_status_events"); op.drop_table("order_status_events")
    op.drop_index("ix_order_items_order_id", table_name="order_items"); op.drop_table("order_items")
    for ix in ("ix_orders_status","ix_orders_seller_id","ix_orders_customer_id","ix_orders_order_number"): op.drop_index(ix, table_name="orders")
    op.drop_table("orders"); op.drop_index("ix_product_images_product_id", table_name="product_images"); op.drop_table("product_images")
    for ix in ("ix_products_name","ix_products_category_id","ix_products_seller_id"): op.drop_index(ix, table_name="products")
    op.drop_table("products"); op.drop_index("ix_categories_slug", table_name="categories"); op.drop_table("categories")
    op.drop_column("users", "is_admin")
