"""Add moderated tailor portfolios and timestamped tailoring progress."""
from alembic import op
import sqlalchemy as sa

revision = "7f2b4d9e6a10"
down_revision = "6e1a3c8f5b42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tailor_portfolio_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tailor_id", sa.Integer(), sa.ForeignKey("tailors.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(140), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("category", sa.String(100), nullable=False),
        sa.Column("specializations", sa.JSON(), nullable=False),
        sa.Column("images", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_tailor_portfolio_entries_tailor_id", "tailor_portfolio_entries", ["tailor_id"])
    op.create_index("ix_tailor_portfolio_entries_category", "tailor_portfolio_entries", ["category"])
    op.create_index("ix_tailor_portfolio_entries_status", "tailor_portfolio_entries", ["status"])
    op.add_column("tailoring_requests", sa.Column("progress_stage", sa.String(32)))
    op.add_column("tailoring_requests", sa.Column("estimated_completion_at", sa.DateTime(timezone=True)))
    op.add_column("tailoring_requests", sa.Column("garment_type", sa.String(100)))
    op.add_column("tailoring_requests", sa.Column("material_type", sa.String(100)))
    op.add_column("tailoring_requests", sa.Column("complexity", sa.String(40)))
    op.add_column("tailoring_request_events", sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))


def downgrade() -> None:
    op.drop_column("tailoring_request_events", "created_at")
    op.drop_column("tailoring_requests", "estimated_completion_at")
    op.drop_column("tailoring_requests", "complexity")
    op.drop_column("tailoring_requests", "material_type")
    op.drop_column("tailoring_requests", "garment_type")
    op.drop_column("tailoring_requests", "progress_stage")
    op.drop_index("ix_tailor_portfolio_entries_status", table_name="tailor_portfolio_entries")
    op.drop_index("ix_tailor_portfolio_entries_category", table_name="tailor_portfolio_entries")
    op.drop_index("ix_tailor_portfolio_entries_tailor_id", table_name="tailor_portfolio_entries")
    op.drop_table("tailor_portfolio_entries")
