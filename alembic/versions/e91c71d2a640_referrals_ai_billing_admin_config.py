"""add referral rewards, AI billing batches and platform settings

Revision ID: e91c71d2a640
Revises: d6a9c1e4f520
"""
from alembic import op
import sqlalchemy as sa


revision = "e91c71d2a640"
down_revision = "d6a9c1e4f520"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tailors", sa.Column("approval_status", sa.String(20), nullable=False, server_default="pending"))
    op.create_index("ix_tailors_approval_status", "tailors", ["approval_status"])
    op.execute("UPDATE tailors SET approval_status = CASE WHEN is_active THEN 'approved' ELSE 'pending' END")
    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(80), primary_key=True),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "referral_codes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("code", sa.String(24), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_referral_codes_user_id", "referral_codes", ["user_id"])
    op.create_index("ix_referral_codes_code", "referral_codes", ["code"])
    op.create_table(
        "referrals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("referrer_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("referred_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("code_id", sa.Integer(), sa.ForeignKey("referral_codes.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("eligibility_event", sa.String(40), nullable=False),
        sa.Column("qualified_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_referrals_referrer_user_id", "referrals", ["referrer_user_id"])
    op.create_index("ix_referrals_referred_user_id", "referrals", ["referred_user_id"])
    op.create_index("ix_referrals_status", "referrals", ["status"])
    op.create_table(
        "referral_awards",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("milestone_count", sa.Integer(), nullable=False),
        sa.Column("reward_options", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="available"),
        sa.Column("selected_plan_id", sa.Integer(), sa.ForeignKey("subscription_plans.id", ondelete="SET NULL")),
        sa.Column("subscription_id", sa.Integer(), sa.ForeignKey("subscriptions.id", ondelete="SET NULL")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("awarded_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "milestone_count", name="uq_referral_award_user_milestone"),
    )
    op.create_index("ix_referral_awards_user_id", "referral_awards", ["user_id"])
    op.create_index("ix_referral_awards_status", "referral_awards", ["status"])
    op.create_table(
        "ai_generation_batches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="processing"),
        sa.Column("result", sa.JSON()),
        sa.Column("generated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("charged_kobo", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_ai_batch_user_key"),
    )
    op.create_index("ix_ai_generation_batches_user_id", "ai_generation_batches", ["user_id"])
    op.create_index("ix_ai_generation_batches_status", "ai_generation_batches", ["status"])
    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("admin_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("target_type", sa.String(80), nullable=False),
        sa.Column("target_id", sa.String(100)),
        sa.Column("details", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_admin_audit_logs_admin_id", "admin_audit_logs", ["admin_id"])
    op.create_index("ix_admin_audit_logs_action", "admin_audit_logs", ["action"])
    op.create_index("ix_admin_audit_logs_created_at", "admin_audit_logs", ["created_at"])


def downgrade() -> None:
    op.drop_table("admin_audit_logs")
    op.drop_table("ai_generation_batches")
    op.drop_table("referral_awards")
    op.drop_table("referrals")
    op.drop_table("referral_codes")
    op.drop_table("platform_settings")
    op.drop_index("ix_tailors_approval_status", table_name="tailors")
    op.drop_column("tailors", "approval_status")
