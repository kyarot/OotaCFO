"""Add persistent tenant-isolated conversation_sessions table for Telegram context.

Revision ID: 0003_add_conversation_sessions
Revises: 0002_revoke_runtime_delete
Create Date: 2026-12-17 11:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_add_conversation_sessions"
down_revision = "0002_revoke_runtime_delete"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create conversation_sessions with PostgreSQL RLS and least-privilege grants."""
    json_type = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite")
    op.create_table(
        "conversation_sessions",
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("sender_id", sa.BigInteger(), nullable=False),
        sa.Column("schema_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("active_domain", sa.String(length=32), nullable=True),
        sa.Column("history_json", json_type, nullable=False),
        sa.Column("prior_context_json", json_type, nullable=True),
        sa.Column("reset_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_conversation_sessions_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_sessions")),
        sa.UniqueConstraint(
            "tenant_id",
            "chat_id",
            "sender_id",
            name=op.f("uq_conversation_sessions_tenant_chat_sender"),
        ),
    )
    op.create_index(
        op.f("ix_conversation_sessions_tenant_id"),
        "conversation_sessions",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_conversation_sessions_tenant_updated"),
        "conversation_sessions",
        ["tenant_id", "updated_at"],
        unique=False,
    )

    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TABLE conversation_sessions ENABLE ROW LEVEL SECURITY")
        op.execute(
            "CREATE POLICY tenant_isolation_conversation_sessions ON conversation_sessions "
            "USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid) "
            "WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)"
        )
        op.execute(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oota_app_role') THEN
                    REVOKE ALL ON TABLE public.conversation_sessions FROM oota_app_role;
                    GRANT SELECT, INSERT, UPDATE ON TABLE public.conversation_sessions TO oota_app_role;
                END IF;
            END
            $$;
            """
        )


def downgrade() -> None:
    """Drop conversation_sessions RLS policy and table cleanly."""
    if op.get_context().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS tenant_isolation_conversation_sessions ON conversation_sessions")
        op.execute("ALTER TABLE conversation_sessions DISABLE ROW LEVEL SECURITY")

    op.drop_index(op.f("ix_conversation_sessions_tenant_updated"), table_name="conversation_sessions")
    op.drop_index(op.f("ix_conversation_sessions_tenant_id"), table_name="conversation_sessions")
    op.drop_table("conversation_sessions")
