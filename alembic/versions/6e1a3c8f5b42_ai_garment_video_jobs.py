"""Add asynchronous AI garment video job records."""
from alembic import op
import sqlalchemy as sa

revision = "6e1a3c8f5b42"
down_revision = "5d9e2a7b4c31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("ai_garment_video_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_reference", sa.String(80), nullable=False, unique=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("design_id", sa.Integer(), sa.ForeignKey("ai_designs.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("provider", sa.String(80)), sa.Column("provider_job_id", sa.String(180)),
        sa.Column("result_video_url", sa.String(1000)), sa.Column("failure_code", sa.String(80)),
        sa.Column("failure_message", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    for column in ("job_reference", "user_id", "design_id", "status"):
        op.create_index(f"ix_ai_garment_video_jobs_{column}", "ai_garment_video_jobs", [column], unique=column == "job_reference")


def downgrade() -> None:
    for column in ("status", "design_id", "user_id", "job_reference"):
        op.drop_index(f"ix_ai_garment_video_jobs_{column}", table_name="ai_garment_video_jobs")
    op.drop_table("ai_garment_video_jobs")
