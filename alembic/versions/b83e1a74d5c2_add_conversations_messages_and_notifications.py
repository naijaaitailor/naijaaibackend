"""add persisted conversations, chat, receipts, notifications and WS tickets

Revision ID: b83e1a74d5c2
Revises: 7ed04c19a2b6
"""
from alembic import op
import sqlalchemy as sa


revision = "b83e1a74d5c2"
down_revision = "7ed04c19a2b6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "conversations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("conversation_type", sa.String(32), nullable=False),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="SET NULL")),
        sa.Column("tailoring_request_id", sa.Integer(), sa.ForeignKey("tailoring_requests.id", ondelete="SET NULL")),
        sa.Column("subject", sa.String(180)),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "(conversation_type = 'order' AND ((order_id IS NOT NULL AND tailoring_request_id IS NULL) OR (order_id IS NULL AND tailoring_request_id IS NOT NULL))) OR (conversation_type != 'order' AND order_id IS NULL AND tailoring_request_id IS NULL)",
            name="ck_conversation_order_reference",
        ),
    )
    op.create_index("ix_conversations_conversation_type", "conversations", ["conversation_type"])
    op.create_index("ix_conversations_order_id", "conversations", ["order_id"])
    op.create_index("ix_conversations_tailoring_request_id", "conversations", ["tailoring_request_id"])
    op.create_index("uq_conversation_order", "conversations", ["order_id"], unique=True)
    op.create_index("uq_conversation_tailoring_request", "conversations", ["tailoring_request_id"], unique=True)
    op.create_index("ix_conversations_status", "conversations", ["status"])

    op.create_table(
        "conversation_participants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("last_read_message_id", sa.Integer()),
        sa.Column("last_read_at", sa.DateTime(timezone=True)),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("uq_conversation_participant", "conversation_participants", ["conversation_id", "user_id"], unique=True)
    op.create_index("ix_conversation_participant_user", "conversation_participants", ["user_id", "conversation_id"])

    op.create_table(
        "message_attachments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("uploaded_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("storage_key", sa.String(80), nullable=False, unique=True),
        sa.Column("original_name", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_message_attachments_conversation_id", "message_attachments", ["conversation_id"])

    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sender_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("body", sa.Text()),
        sa.Column("attachment_id", sa.Integer(), sa.ForeignKey("message_attachments.id", ondelete="SET NULL")),
        sa.Column("reply_to_id", sa.Integer(), sa.ForeignKey("conversation_messages.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_conversation_messages_conversation_id", "conversation_messages", ["conversation_id"])
    op.create_index("ix_conversation_messages_sender_id", "conversation_messages", ["sender_id"])
    op.create_index("ix_conversation_messages_created_at", "conversation_messages", ["created_at"])

    op.create_table(
        "message_receipts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("conversation_messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("read_at", sa.DateTime(timezone=True)),
    )
    op.create_index("uq_message_receipt_recipient", "message_receipts", ["message_id", "user_id"], unique=True)
    op.create_index("ix_message_receipt_unread", "message_receipts", ["user_id", "read_at"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("body", sa.String(500), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("conversations.id", ondelete="CASCADE")),
        sa.Column("message_id", sa.Integer(), sa.ForeignKey("conversation_messages.id", ondelete="CASCADE")),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="SET NULL")),
        sa.Column("tailoring_request_id", sa.Integer(), sa.ForeignKey("tailoring_requests.id", ondelete="SET NULL")),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])
    op.create_index("ix_notifications_is_read", "notifications", ["is_read"])
    op.create_index("ix_notifications_created_at", "notifications", ["created_at"])

    op.create_table(
        "messaging_ws_tickets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_messaging_ws_tickets_user_id", "messaging_ws_tickets", ["user_id"])
    op.create_index("ix_messaging_ws_tickets_expires_at", "messaging_ws_tickets", ["expires_at"])


def downgrade():
    op.drop_index("ix_messaging_ws_tickets_expires_at", table_name="messaging_ws_tickets")
    op.drop_index("ix_messaging_ws_tickets_user_id", table_name="messaging_ws_tickets")
    op.drop_table("messaging_ws_tickets")
    op.drop_index("ix_notifications_created_at", table_name="notifications")
    op.drop_index("ix_notifications_is_read", table_name="notifications")
    op.drop_index("ix_notifications_user_id", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index("ix_message_receipt_unread", table_name="message_receipts")
    op.drop_index("uq_message_receipt_recipient", table_name="message_receipts")
    op.drop_table("message_receipts")
    op.drop_index("ix_conversation_messages_created_at", table_name="conversation_messages")
    op.drop_index("ix_conversation_messages_sender_id", table_name="conversation_messages")
    op.drop_index("ix_conversation_messages_conversation_id", table_name="conversation_messages")
    op.drop_table("conversation_messages")
    op.drop_index("ix_message_attachments_conversation_id", table_name="message_attachments")
    op.drop_table("message_attachments")
    op.drop_index("ix_conversation_participant_user", table_name="conversation_participants")
    op.drop_index("uq_conversation_participant", table_name="conversation_participants")
    op.drop_table("conversation_participants")
    op.drop_index("ix_conversations_status", table_name="conversations")
    op.drop_index("ix_conversations_order_id", table_name="conversations")
    op.drop_index("uq_conversation_order", table_name="conversations")
    op.drop_index("uq_conversation_tailoring_request", table_name="conversations")
    op.drop_index("ix_conversations_tailoring_request_id", table_name="conversations")
    op.drop_index("ix_conversations_conversation_type", table_name="conversations")
    op.drop_table("conversations")
