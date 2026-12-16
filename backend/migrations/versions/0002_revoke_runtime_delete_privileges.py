"""Revoke unnecessary DELETE privileges on audit/evidence tables from oota_app_role.

Revision ID: 0002_revoke_runtime_delete
Revises: 0001_initial_schema
Create Date: 2026-12-16 10:30:00
"""

from __future__ import annotations

from alembic import op

revision = "0002_revoke_runtime_delete"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None

PROTECTED_EVIDENCE_TABLES: tuple[str, ...] = (
    "vendor_payment_allocations",
    "reconciliation_matches",
    "import_errors",
)


def upgrade() -> None:
    """Revoke DELETE while preserving SELECT, INSERT, UPDATE on financial evidence tables."""
    table_list = ", ".join(f"public.{name}" for name in PROTECTED_EVIDENCE_TABLES)
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oota_app_role') THEN
                REVOKE DELETE ON TABLE {table_list} FROM oota_app_role;
                GRANT SELECT, INSERT, UPDATE ON TABLE {table_list} TO oota_app_role;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Restore previous DELETE privileges on downgrade."""
    table_list = ", ".join(f"public.{name}" for name in PROTECTED_EVIDENCE_TABLES)
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oota_app_role') THEN
                GRANT DELETE ON TABLE {table_list} TO oota_app_role;
            END IF;
        END
        $$;
        """
    )
