"""Initial Oota CFO PostgreSQL schema with tenant isolation and source lineage.

Revision ID: 0001_initial_schema
Revises: 
Create Date: 2026-12-16 09:45:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0001_initial_schema'
down_revision = None
branch_labels = None
depends_on = None

TENANT_OWNED_TABLES: tuple[str, ...] = (
    'import_batches',
    'import_files',
    'reconciliation_runs',
    'raw_import_rows',
    'reconciliation_matches',
    'financial_accounts',
    'import_errors',
    'outlets',
    'source_snapshots',
    'vendors',
    'bank_transactions',
    'cash_upi_variances',
    'catering_invoices',
    'cost_centers',
    'daily_sales',
    'financial_account_balance_snapshots',
    'petty_cash_transactions',
    'aggregator_settlements',
    'purchase_invoices',
    'vendor_payment_allocations',
)


def upgrade() -> None:
    op.create_table(
        'tenants',
        sa.Column('code', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('reporting_currency', sa.String(length=3), server_default='INR', nullable=False),
        sa.Column('timezone', sa.String(length=64), server_default='Asia/Kolkata', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.UniqueConstraint('code', name=op.f('uq_tenants_code')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_tenants')),
    )

    op.create_table(
        'import_batches',
        sa.Column('status', sa.String(length=32), server_default='queued', nullable=False),
        sa.Column('current_stage', sa.String(length=32), server_default='queued', nullable=False),
        sa.Column('progress_percent', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('dataset_type', sa.String(length=64), nullable=False),
        sa.Column('mode', sa.String(length=16), nullable=False),
        sa.Column('total_files', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('total_rows', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('accepted_rows', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('rejected_rows', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('summary_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_by', sa.String(length=100), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_import_batches_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.CheckConstraint('total_files >= 0', name=op.f('ck_import_batches_total_files_non_negative')),
        sa.CheckConstraint('progress_percent >= 0 AND progress_percent <= 100', name=op.f('ck_import_batches_progress_range')),
        sa.CheckConstraint('total_rows >= 0 AND accepted_rows >= 0 AND rejected_rows >= 0', name=op.f('ck_import_batches_row_counts_non_negative')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_import_batches')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_import_batches_tenant_id_id')),
    )
    op.create_index(op.f('ix_import_batches_tenant_created'), 'import_batches', ['tenant_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_import_batches_tenant_id'), 'import_batches', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_import_batches_tenant_status'), 'import_batches', ['tenant_id', 'status'], unique=False)

    op.create_table(
        'import_files',
        sa.Column('import_batch_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('original_filename', sa.String(length=255), nullable=False),
        sa.Column('file_extension', sa.String(length=16), nullable=False),
        sa.Column('file_size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('file_sha256', sa.String(length=64), nullable=False),
        sa.Column('storage_bucket', sa.String(length=100), nullable=True),
        sa.Column('storage_path', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=32), server_default='uploaded', nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.UniqueConstraint('tenant_id', 'import_batch_id', 'file_sha256', 'original_filename', name=op.f('uq_import_files_batch_file')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_import_files_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_import_files_tenant_id_id')),
        sa.CheckConstraint('file_size_bytes >= 0', name=op.f('ck_import_files_file_size_non_negative')),
        sa.ForeignKeyConstraint(['tenant_id', 'import_batch_id'], ['import_batches.tenant_id', 'import_batches.id'], name=op.f('fk_import_files_tenant_batch'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_import_files')),
    )
    op.create_index(op.f('ix_import_files_batch_id'), 'import_files', ['import_batch_id'], unique=False)
    op.create_index(op.f('ix_import_files_tenant_id'), 'import_files', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_import_files_tenant_sha256'), 'import_files', ['tenant_id', 'file_sha256'], unique=False)

    op.create_table(
        'reconciliation_runs',
        sa.Column('import_batch_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('run_type', sa.String(length=64), nullable=False),
        sa.Column('period_from', sa.Date(), nullable=True),
        sa.Column('period_to', sa.Date(), nullable=True),
        sa.Column('status', sa.String(length=32), server_default='running', nullable=False),
        sa.Column('matched_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('unmatched_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('variance_amount', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('summary_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_reconciliation_runs_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_reconciliation_runs')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_reconciliation_runs_tenant_id_id')),
        sa.CheckConstraint('matched_count >= 0 AND unmatched_count >= 0', name=op.f('ck_reconciliation_runs_reconciliation_counts_non_negative')),
        sa.ForeignKeyConstraint(['tenant_id', 'import_batch_id'], ['import_batches.tenant_id', 'import_batches.id'], name=op.f('fk_recon_runs_tenant_batch'), ondelete='RESTRICT'),
    )
    op.create_index(op.f('ix_reconciliation_runs_tenant_id'), 'reconciliation_runs', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_reconciliation_runs_tenant_type'), 'reconciliation_runs', ['tenant_id', 'run_type', 'started_at'], unique=False)

    op.create_table(
        'raw_import_rows',
        sa.Column('import_batch_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('import_file_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('source_file_sha256', sa.String(length=64), nullable=False),
        sa.Column('source_sheet', sa.String(length=100), nullable=False),
        sa.Column('source_row_number', sa.Integer(), nullable=False),
        sa.Column('raw_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('normalized_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('transformation_metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('validation_status', sa.String(length=32), server_default='pending', nullable=False),
        sa.Column('row_fingerprint', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_raw_import_rows_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.CheckConstraint('source_row_number >= 1', name=op.f('ck_raw_import_rows_source_row_number_positive')),
        sa.ForeignKeyConstraint(['tenant_id', 'import_batch_id'], ['import_batches.tenant_id', 'import_batches.id'], name=op.f('fk_raw_import_rows_tenant_batch'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['tenant_id', 'import_file_id'], ['import_files.tenant_id', 'import_files.id'], name=op.f('fk_raw_import_rows_tenant_file'), ondelete='CASCADE'),
        sa.UniqueConstraint('tenant_id', 'source_file_sha256', 'source_sheet', 'source_row_number', name=op.f('uq_raw_import_rows_source_identity')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_raw_import_rows_tenant_id_id')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_raw_import_rows')),
    )
    op.create_index(op.f('ix_raw_import_rows_batch_sheet'), 'raw_import_rows', ['import_batch_id', 'source_sheet'], unique=False)
    op.create_index(op.f('ix_raw_import_rows_tenant_id'), 'raw_import_rows', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_raw_import_rows_tenant_status'), 'raw_import_rows', ['tenant_id', 'validation_status'], unique=False)

    op.create_table(
        'reconciliation_matches',
        sa.Column('reconciliation_run_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('source_entity_type', sa.String(length=64), nullable=False),
        sa.Column('source_entity_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('target_entity_type', sa.String(length=64), nullable=True),
        sa.Column('target_entity_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('match_status', sa.String(length=32), nullable=False),
        sa.Column('confidence', sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column('expected_amount', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('actual_amount', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('variance_amount', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('reviewed_by', sa.String(length=100), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'reconciliation_run_id'], ['reconciliation_runs.tenant_id', 'reconciliation_runs.id'], name=op.f('fk_recon_matches_tenant_run'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_reconciliation_matches')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_reconciliation_matches_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.CheckConstraint("match_status IN ('matched', 'partial', 'short', 'unmatched', 'ambiguous')", name=op.f('ck_reconciliation_matches_valid_reconciliation_match_status')),
    )
    op.create_index(op.f('ix_reconciliation_matches_run_status'), 'reconciliation_matches', ['reconciliation_run_id', 'match_status'], unique=False)
    op.create_index(op.f('ix_reconciliation_matches_source'), 'reconciliation_matches', ['tenant_id', 'source_entity_type', 'source_entity_id'], unique=False)
    op.create_index(op.f('ix_reconciliation_matches_tenant_id'), 'reconciliation_matches', ['tenant_id'], unique=False)

    op.create_table(
        'financial_accounts',
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('account_code', sa.String(length=64), nullable=False),
        sa.Column('account_name', sa.String(length=150), nullable=False),
        sa.Column('account_type', sa.String(length=32), nullable=False),
        sa.Column('institution_name', sa.String(length=150), nullable=False),
        sa.Column('branch_or_scope', sa.String(length=150), nullable=True),
        sa.Column('account_number_masked', sa.String(length=32), nullable=True),
        sa.Column('ifsc_masked', sa.String(length=16), nullable=True),
        sa.Column('currency', sa.String(length=3), server_default='INR', nullable=False),
        sa.Column('used_for', sa.Text(), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_financial_accounts_tenant_id_id')),
        sa.UniqueConstraint('tenant_id', 'account_code', name=op.f('uq_financial_accounts_tenant_code')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_financial_accounts_tenant_raw_row'), ondelete='RESTRICT'),
        sa.CheckConstraint("account_type IN ('bank_current', 'payment_gateway', 'card_acquirer', 'cash_in_hand')", name=op.f('ck_financial_accounts_valid_financial_account_type')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_financial_accounts_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_financial_accounts')),
    )
    op.create_index(op.f('ix_financial_accounts_tenant_id'), 'financial_accounts', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_financial_accounts_tenant_type'), 'financial_accounts', ['tenant_id', 'account_type'], unique=False)

    op.create_table(
        'import_errors',
        sa.Column('import_batch_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('import_file_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('source_sheet', sa.String(length=100), nullable=False),
        sa.Column('source_row_number', sa.Integer(), nullable=True),
        sa.Column('field_name', sa.String(length=100), nullable=True),
        sa.Column('error_code', sa.String(length=64), nullable=False),
        sa.Column('severity', sa.String(length=16), server_default='error', nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('raw_value', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'import_batch_id'], ['import_batches.tenant_id', 'import_batches.id'], name=op.f('fk_import_errors_tenant_batch'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_import_errors_tenant_raw_row'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_import_errors')),
        sa.ForeignKeyConstraint(['tenant_id', 'import_file_id'], ['import_files.tenant_id', 'import_files.id'], name=op.f('fk_import_errors_tenant_file'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_import_errors_tenant_id_tenants'), ondelete='RESTRICT'),
    )
    op.create_index(op.f('ix_import_errors_batch_severity'), 'import_errors', ['import_batch_id', 'severity'], unique=False)
    op.create_index(op.f('ix_import_errors_raw_row'), 'import_errors', ['raw_import_row_id'], unique=False)
    op.create_index(op.f('ix_import_errors_tenant_id'), 'import_errors', ['tenant_id'], unique=False)

    op.create_table(
        'outlets',
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('outlet_code', sa.String(length=16), nullable=False),
        sa.Column('outlet_name', sa.String(length=100), nullable=False),
        sa.Column('address', sa.Text(), nullable=True),
        sa.Column('outlet_format', sa.String(length=64), nullable=False),
        sa.Column('is_central_kitchen', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('seats', sa.Integer(), nullable=True),
        sa.Column('swiggy_restaurant_id', sa.String(length=32), nullable=True),
        sa.Column('zomato_restaurant_id', sa.String(length=32), nullable=True),
        sa.Column('upi_mid', sa.String(length=32), nullable=True),
        sa.Column('card_mid', sa.String(length=32), nullable=True),
        sa.Column('outlet_manager', sa.String(length=100), nullable=True),
        sa.Column('cashiers_raw', sa.Text(), nullable=True),
        sa.Column('cashier_names', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('pos_system', sa.String(length=50), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('seats IS NULL OR seats >= 0', name=op.f('ck_outlets_seats_non_negative')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_outlets_tenant_id_id')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_outlets_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_outlets')),
        sa.UniqueConstraint('tenant_id', 'outlet_code', name=op.f('uq_outlets_tenant_code')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_outlets_tenant_raw_row'), ondelete='RESTRICT'),
    )
    op.create_index(op.f('ix_outlets_tenant_id'), 'outlets', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_outlets_tenant_name'), 'outlets', ['tenant_id', 'outlet_name'], unique=False)
    op.create_index(op.f('uq_outlets_tenant_card_mid'), 'outlets', ['tenant_id', 'card_mid'], unique=True, postgresql_where=sa.text('card_mid IS NOT NULL'), sqlite_where=sa.text('card_mid IS NOT NULL'))
    op.create_index(op.f('uq_outlets_tenant_swiggy_id'), 'outlets', ['tenant_id', 'swiggy_restaurant_id'], unique=True, postgresql_where=sa.text('swiggy_restaurant_id IS NOT NULL'), sqlite_where=sa.text('swiggy_restaurant_id IS NOT NULL'))
    op.create_index(op.f('uq_outlets_tenant_upi_mid'), 'outlets', ['tenant_id', 'upi_mid'], unique=True, postgresql_where=sa.text('upi_mid IS NOT NULL'), sqlite_where=sa.text('upi_mid IS NOT NULL'))
    op.create_index(op.f('uq_outlets_tenant_zomato_id'), 'outlets', ['tenant_id', 'zomato_restaurant_id'], unique=True, postgresql_where=sa.text('zomato_restaurant_id IS NOT NULL'), sqlite_where=sa.text('zomato_restaurant_id IS NOT NULL'))

    op.create_table(
        'source_snapshots',
        sa.Column('import_batch_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('import_file_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('snapshot_type', sa.String(length=64), nullable=False),
        sa.Column('as_of_date', sa.Date(), nullable=True),
        sa.Column('entity_key', sa.String(length=150), nullable=False),
        sa.Column('metrics_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('formula_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_source_snapshots_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id', 'import_batch_id'], ['import_batches.tenant_id', 'import_batches.id'], name=op.f('fk_source_snapshots_tenant_batch'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_source_snapshots')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_source_snapshots_tenant_raw_row'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['tenant_id', 'import_file_id'], ['import_files.tenant_id', 'import_files.id'], name=op.f('fk_source_snapshots_tenant_file'), ondelete='CASCADE'),
    )
    op.create_index(op.f('ix_source_snapshots_batch_type'), 'source_snapshots', ['import_batch_id', 'snapshot_type'], unique=False)
    op.create_index(op.f('ix_source_snapshots_tenant_as_of'), 'source_snapshots', ['tenant_id', 'snapshot_type', 'as_of_date'], unique=False)
    op.create_index(op.f('ix_source_snapshots_tenant_id'), 'source_snapshots', ['tenant_id'], unique=False)

    op.create_table(
        'vendors',
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('vendor_id', sa.String(length=32), nullable=False),
        sa.Column('vendor_name', sa.String(length=200), nullable=False),
        sa.Column('category', sa.String(length=100), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('gstin', sa.String(length=15), nullable=True),
        sa.Column('area', sa.String(length=100), nullable=True),
        sa.Column('credit_days', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('contact_person', sa.String(length=100), nullable=True),
        sa.Column('phone_masked', sa.String(length=32), nullable=True),
        sa.Column('bank_name', sa.String(length=100), nullable=True),
        sa.Column('account_no_masked', sa.String(length=32), nullable=True),
        sa.Column('onboarded_on', sa.Date(), nullable=True),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_vendors_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.CheckConstraint('credit_days >= 0', name=op.f('ck_vendors_credit_days_non_negative')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_vendors_tenant_id_id')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_vendors_tenant_raw_row'), ondelete='RESTRICT'),
        sa.UniqueConstraint('tenant_id', 'vendor_id', name=op.f('uq_vendors_tenant_vendor_id')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_vendors')),
    )
    op.create_index(op.f('ix_vendors_tenant_category'), 'vendors', ['tenant_id', 'category'], unique=False)
    op.create_index(op.f('ix_vendors_tenant_id'), 'vendors', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_vendors_tenant_status'), 'vendors', ['tenant_id', 'status'], unique=False)

    op.create_table(
        'bank_transactions',
        sa.Column('financial_account_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('outlet_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('txn_date', sa.Date(), nullable=False),
        sa.Column('value_date', sa.Date(), nullable=False),
        sa.Column('narration', sa.Text(), nullable=False),
        sa.Column('ref_no', sa.String(length=64), nullable=True),
        sa.Column('withdrawal_dr', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('deposit_cr', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('balance', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('txn_category', sa.String(length=64), nullable=True),
        sa.Column('extracted_utr', sa.String(length=64), nullable=True),
        sa.Column('extracted_mid', sa.String(length=32), nullable=True),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_bank_transactions')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_bank_transactions_tenant_id_id')),
        sa.ForeignKeyConstraint(['tenant_id', 'financial_account_id'], ['financial_accounts.tenant_id', 'financial_accounts.id'], name=op.f('fk_bank_txns_tenant_fin_account'), ondelete='RESTRICT'),
        sa.CheckConstraint('NOT (withdrawal_dr IS NOT NULL AND deposit_cr IS NOT NULL)', name=op.f('ck_bank_transactions_bank_single_sided_entry')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_bank_txns_tenant_raw_row'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id', 'outlet_id'], ['outlets.tenant_id', 'outlets.id'], name=op.f('fk_bank_txns_tenant_outlet'), ondelete='RESTRICT'),
        sa.CheckConstraint('(withdrawal_dr IS NULL OR withdrawal_dr >= 0) AND (deposit_cr IS NULL OR deposit_cr >= 0)', name=op.f('ck_bank_transactions_bank_amounts_non_negative')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_bank_transactions_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.UniqueConstraint('raw_import_row_id', name=op.f('uq_bank_transactions_raw_import_row_id')),
    )
    op.create_index(op.f('ix_bank_transactions_tenant_account_date'), 'bank_transactions', ['tenant_id', 'financial_account_id', 'txn_date'], unique=False)
    op.create_index(op.f('ix_bank_transactions_tenant_category'), 'bank_transactions', ['tenant_id', 'txn_category', 'txn_date'], unique=False)
    op.create_index(op.f('ix_bank_transactions_tenant_id'), 'bank_transactions', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_bank_transactions_tenant_utr'), 'bank_transactions', ['tenant_id', 'extracted_utr'], unique=False)
    op.create_index(op.f('uq_bank_transactions_account_ref_no'), 'bank_transactions', ['tenant_id', 'financial_account_id', 'ref_no'], unique=True, postgresql_where=sa.text('ref_no IS NOT NULL'), sqlite_where=sa.text('ref_no IS NOT NULL'))

    op.create_table(
        'cash_upi_variances',
        sa.Column('outlet_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('business_date', sa.Date(), nullable=False),
        sa.Column('outlet_raw', sa.String(length=100), nullable=False),
        sa.Column('cashier', sa.String(length=100), nullable=False),
        sa.Column('cash_per_pos', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('upi_per_pos', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('cash_counted', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('upi_per_app_report', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('cash_difference', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('upi_difference', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('net_difference', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('cashier_remarks', sa.Text(), nullable=True),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_cash_upi_variances_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.UniqueConstraint('raw_import_row_id', name=op.f('uq_cash_upi_variances_raw_import_row_id')),
        sa.CheckConstraint('cash_per_pos >= 0 AND upi_per_pos >= 0 AND cash_counted >= 0 AND upi_per_app_report >= 0', name=op.f('ck_cash_upi_variances_variance_base_amounts_non_negative')),
        sa.ForeignKeyConstraint(['tenant_id', 'outlet_id'], ['outlets.tenant_id', 'outlets.id'], name=op.f('fk_cash_upi_variances_tenant_outlet'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_cash_upi_variances_tenant_raw_row'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cash_upi_variances')),
    )
    op.create_index(op.f('ix_cash_upi_variances_candidate_key'), 'cash_upi_variances', ['tenant_id', 'business_date', 'outlet_id', 'cashier'], unique=False)
    op.create_index(op.f('ix_cash_upi_variances_tenant_id'), 'cash_upi_variances', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_cash_upi_variances_tenant_outlet_date'), 'cash_upi_variances', ['tenant_id', 'outlet_id', 'business_date'], unique=False)

    op.create_table(
        'catering_invoices',
        sa.Column('outlet_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('invoice_no', sa.String(length=64), nullable=False),
        sa.Column('invoice_date', sa.Date(), nullable=False),
        sa.Column('event_date', sa.Date(), nullable=False),
        sa.Column('client_name', sa.String(length=200), nullable=False),
        sa.Column('pax', sa.Integer(), nullable=False),
        sa.Column('rate_per_plate', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('gross_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('discount_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('net_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('gst_rate', sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column('gst_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('invoice_total', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('credit_days', sa.Integer(), nullable=False),
        sa.Column('due_date', sa.Date(), nullable=False),
        sa.Column('amount_received', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('received_on', sa.Date(), nullable=True),
        sa.Column('balance_due', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('amount_received >= 0 AND balance_due >= 0', name=op.f('ck_catering_invoices_catering_receivables_non_negative')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_catering_invoices_tenant_raw_row'), ondelete='RESTRICT'),
        sa.CheckConstraint('credit_days >= 0', name=op.f('ck_catering_invoices_catering_credit_days_non_negative')),
        sa.ForeignKeyConstraint(['tenant_id', 'outlet_id'], ['outlets.tenant_id', 'outlets.id'], name=op.f('fk_catering_invoices_tenant_outlet'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_catering_invoices_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.CheckConstraint('pax >= 1', name=op.f('ck_catering_invoices_pax_positive')),
        sa.UniqueConstraint('tenant_id', 'invoice_no', name=op.f('uq_catering_invoices_invoice_no')),
        sa.UniqueConstraint('raw_import_row_id', name=op.f('uq_catering_invoices_raw_import_row_id')),
        sa.CheckConstraint('rate_per_plate >= 0 AND gross_amount >= 0 AND discount_amount >= 0 AND net_amount >= 0 AND invoice_total >= 0', name=op.f('ck_catering_invoices_catering_amounts_non_negative')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_catering_invoices')),
    )
    op.create_index(op.f('ix_catering_invoices_tenant_event_date'), 'catering_invoices', ['tenant_id', 'event_date'], unique=False)
    op.create_index(op.f('ix_catering_invoices_tenant_id'), 'catering_invoices', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_catering_invoices_tenant_status_due'), 'catering_invoices', ['tenant_id', 'status', 'due_date'], unique=False)

    op.create_table(
        'cost_centers',
        sa.Column('parent_outlet_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('cost_center_code', sa.String(length=32), nullable=False),
        sa.Column('cost_center_name', sa.String(length=150), nullable=False),
        sa.Column('cost_center_type', sa.String(length=32), nullable=False),
        sa.Column('source_aliases', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cost_centers')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_cost_centers_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.UniqueConstraint('tenant_id', 'cost_center_code', name=op.f('uq_cost_centers_tenant_code')),
        sa.CheckConstraint("cost_center_type IN ('commercial_outlet', 'central_kitchen', 'staff_canteen')", name=op.f('ck_cost_centers_valid_cost_center_type')),
        sa.ForeignKeyConstraint(['tenant_id', 'parent_outlet_id'], ['outlets.tenant_id', 'outlets.id'], name=op.f('fk_cost_centers_tenant_parent_outlet'), ondelete='RESTRICT'),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_cost_centers_tenant_id_id')),
    )
    op.create_index(op.f('ix_cost_centers_parent_outlet'), 'cost_centers', ['tenant_id', 'parent_outlet_id'], unique=False)
    op.create_index(op.f('ix_cost_centers_tenant_id'), 'cost_centers', ['tenant_id'], unique=False)

    op.create_table(
        'daily_sales',
        sa.Column('outlet_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('sale_date', sa.Date(), nullable=False),
        sa.Column('outlet_code', sa.String(length=16), nullable=False),
        sa.Column('channel', sa.String(length=32), nullable=False),
        sa.Column('orders_count', sa.Integer(), nullable=False),
        sa.Column('gross_sales', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('discounts', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('loyalty_redeemed', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('net_sales', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('gst_rate', sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column('gst_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('total_billed', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('cash_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('upi_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('card_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('credit_or_aggregator_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('aggregator_commission', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('gst_on_commission', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('penalties', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('is_catering_channel', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('cash_amount >= 0 AND upi_amount >= 0 AND card_amount >= 0 AND credit_or_aggregator_amount >= 0', name=op.f('ck_daily_sales_tenders_non_negative')),
        sa.UniqueConstraint('tenant_id', 'sale_date', 'outlet_code', 'channel', name=op.f('uq_daily_sales_business_key')),
        sa.CheckConstraint('gross_sales >= 0 AND discounts >= 0 AND loyalty_redeemed >= 0', name=op.f('ck_daily_sales_sales_components_non_negative')),
        sa.UniqueConstraint('raw_import_row_id', name=op.f('uq_daily_sales_raw_import_row_id')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_daily_sales_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.CheckConstraint('net_sales >= 0 AND gst_amount >= 0 AND total_billed >= 0', name=op.f('ck_daily_sales_sales_totals_non_negative')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_daily_sales')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_daily_sales_tenant_raw_row'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id', 'outlet_id'], ['outlets.tenant_id', 'outlets.id'], name=op.f('fk_daily_sales_tenant_outlet'), ondelete='RESTRICT'),
        sa.CheckConstraint('orders_count >= 0', name=op.f('ck_daily_sales_orders_count_non_negative')),
    )
    op.create_index(op.f('ix_daily_sales_tenant_channel_date'), 'daily_sales', ['tenant_id', 'channel', 'sale_date'], unique=False)
    op.create_index(op.f('ix_daily_sales_tenant_id'), 'daily_sales', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_daily_sales_tenant_outlet_date'), 'daily_sales', ['tenant_id', 'outlet_id', 'sale_date'], unique=False)

    op.create_table(
        'financial_account_balance_snapshots',
        sa.Column('financial_account_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('snapshot_kind', sa.String(length=32), nullable=False),
        sa.Column('balance_date', sa.Date(), nullable=False),
        sa.Column('balance_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('source_label', sa.String(length=100), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'financial_account_id'], ['financial_accounts.tenant_id', 'financial_accounts.id'], name=op.f('fk_acct_bal_snapshots_tenant_account'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_financial_account_balance_snapshots')),
        sa.UniqueConstraint('tenant_id', 'financial_account_id', 'snapshot_kind', 'balance_date', name=op.f('uq_account_balance_snapshot_key')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_acct_bal_snapshots_tenant_raw_row'), ondelete='RESTRICT'),
        sa.CheckConstraint("snapshot_kind IN ('opening_balance', 'closing_balance', 'daily_eod')", name=op.f('ck_financial_account_balance_snapshots_valid_kind')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_financial_account_balance_snapshots_tenant_id_tenants'), ondelete='RESTRICT'),
    )
    op.create_index(op.f('ix_account_balance_snapshots_account_date'), 'financial_account_balance_snapshots', ['tenant_id', 'financial_account_id', 'balance_date'], unique=False)
    op.create_index(op.f('ix_financial_account_balance_snapshots_tenant_id'), 'financial_account_balance_snapshots', ['tenant_id'], unique=False)

    op.create_table(
        'petty_cash_transactions',
        sa.Column('outlet_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('txn_date', sa.Date(), nullable=False),
        sa.Column('outlet_raw', sa.String(length=100), nullable=False),
        sa.Column('item', sa.String(length=150), nullable=False),
        sa.Column('paid_to', sa.String(length=150), nullable=True),
        sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('bill_available', sa.Boolean(), nullable=False),
        sa.Column('paid_by_cashier', sa.String(length=100), nullable=False),
        sa.Column('duplicate_fingerprint', sa.String(length=64), nullable=False),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'outlet_id'], ['outlets.tenant_id', 'outlets.id'], name=op.f('fk_petty_cash_tenant_outlet'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_petty_cash_transactions_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.CheckConstraint('amount > 0', name=op.f('ck_petty_cash_transactions_petty_cash_amount_positive')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_petty_cash_transactions')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_petty_cash_tenant_raw_row'), ondelete='RESTRICT'),
        sa.UniqueConstraint('raw_import_row_id', name=op.f('uq_petty_cash_transactions_raw_import_row_id')),
    )
    op.create_index(op.f('ix_petty_cash_duplicate_fingerprint'), 'petty_cash_transactions', ['tenant_id', 'duplicate_fingerprint'], unique=False)
    op.create_index(op.f('ix_petty_cash_tenant_outlet_date'), 'petty_cash_transactions', ['tenant_id', 'outlet_id', 'txn_date'], unique=False)
    op.create_index(op.f('ix_petty_cash_transactions_tenant_id'), 'petty_cash_transactions', ['tenant_id'], unique=False)

    op.create_table(
        'aggregator_settlements',
        sa.Column('outlet_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('bank_transaction_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('settlement_id', sa.String(length=64), nullable=False),
        sa.Column('aggregator', sa.String(length=32), nullable=False),
        sa.Column('restaurant_id', sa.String(length=32), nullable=False),
        sa.Column('period_from', sa.Date(), nullable=False),
        sa.Column('period_to', sa.Date(), nullable=False),
        sa.Column('orders_count', sa.Integer(), nullable=False),
        sa.Column('net_order_value', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('commission_rate', sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column('commission', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('gst_on_commission', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('penalties', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('ads_promotions', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('tds_194o', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('payout_expected', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('payout_date', sa.Date(), nullable=False),
        sa.Column('amount_received', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('utr', sa.String(length=64), nullable=True),
        sa.Column('difference', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('remarks', sa.Text(), nullable=True),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('orders_count >= 0', name=op.f('ck_aggregator_settlements_settlement_orders_non_negative')),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_agg_settlements_tenant_raw_row'), ondelete='RESTRICT'),
        sa.UniqueConstraint('tenant_id', 'settlement_id', name=op.f('uq_aggregator_settlements_settlement_id')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_aggregator_settlements')),
        sa.CheckConstraint('net_order_value >= 0 AND commission >= 0 AND gst_on_commission >= 0 AND penalties >= 0 AND ads_promotions >= 0 AND tds_194o >= 0', name=op.f('ck_aggregator_settlements_settlement_components_non_negative')),
        sa.UniqueConstraint('raw_import_row_id', name=op.f('uq_aggregator_settlements_raw_import_row_id')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_aggregator_settlements_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id', 'bank_transaction_id'], ['bank_transactions.tenant_id', 'bank_transactions.id'], name=op.f('fk_agg_settlements_tenant_bank_txn'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id', 'outlet_id'], ['outlets.tenant_id', 'outlets.id'], name=op.f('fk_agg_settlements_tenant_outlet'), ondelete='RESTRICT'),
        sa.CheckConstraint('period_to >= period_from', name=op.f('ck_aggregator_settlements_valid_settlement_period')),
    )
    op.create_index(op.f('ix_aggregator_settlements_tenant_id'), 'aggregator_settlements', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_aggregator_settlements_tenant_outlet_period'), 'aggregator_settlements', ['tenant_id', 'outlet_id', 'period_from', 'period_to'], unique=False)
    op.create_index(op.f('ix_aggregator_settlements_tenant_payout_date'), 'aggregator_settlements', ['tenant_id', 'aggregator', 'payout_date'], unique=False)
    op.create_index(op.f('ix_aggregator_settlements_tenant_utr'), 'aggregator_settlements', ['tenant_id', 'utr'], unique=False)

    op.create_table(
        'purchase_invoices',
        sa.Column('vendor_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('cost_center_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('raw_import_row_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('vendor_invoice_no', sa.String(length=64), nullable=False),
        sa.Column('normalized_vendor_invoice_no', sa.String(length=64), nullable=False),
        sa.Column('raw_invoice_date', sa.String(length=64), nullable=False),
        sa.Column('invoice_date', sa.Date(), nullable=True),
        sa.Column('date_parsing_rule', sa.String(length=64), nullable=False),
        sa.Column('date_validation_status', sa.String(length=32), nullable=False),
        sa.Column('vendor_name_as_on_bill', sa.String(length=200), nullable=False),
        sa.Column('raw_vendor_gstin', sa.String(length=32), nullable=True),
        sa.Column('master_reference_gstin', sa.String(length=15), nullable=True),
        sa.Column('gstin_resolution_status', sa.String(length=32), nullable=False),
        sa.Column('bill_to_raw', sa.String(length=150), nullable=False),
        sa.Column('category', sa.String(length=100), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('taxable_value', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('gst_rate', sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column('cgst', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('sgst', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('igst', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('invoice_total', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('due_date', sa.Date(), nullable=False),
        sa.Column('amount_paid', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('balance_due', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('payment_status', sa.String(length=32), nullable=False),
        sa.Column('source_payment_ref', sa.String(length=64), nullable=True),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'raw_import_row_id'], ['raw_import_rows.tenant_id', 'raw_import_rows.id'], name=op.f('fk_purchase_invoices_tenant_raw_row'), ondelete='RESTRICT'),
        sa.CheckConstraint('taxable_value >= 0 AND cgst >= 0 AND sgst >= 0 AND igst >= 0 AND invoice_total >= 0', name=op.f('ck_purchase_invoices_purchase_amounts_non_negative')),
        sa.UniqueConstraint('raw_import_row_id', name=op.f('uq_purchase_invoices_raw_import_row_id')),
        sa.ForeignKeyConstraint(['tenant_id', 'cost_center_id'], ['cost_centers.tenant_id', 'cost_centers.id'], name=op.f('fk_purchase_invoices_tenant_cost_center'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_purchase_invoices_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.CheckConstraint("date_validation_status IN ('valid', 'valid_with_credit_days_match', 'quarantined_mismatch', 'invalid')", name=op.f('ck_purchase_invoices_valid_date_validation_status')),
        sa.CheckConstraint('amount_paid >= 0 AND balance_due >= 0', name=op.f('ck_purchase_invoices_purchase_balances_non_negative')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_purchase_invoices')),
        sa.CheckConstraint("gstin_resolution_status IN ('source_provided', 'master_reference_only', 'missing', 'conflict')", name=op.f('ck_purchase_invoices_valid_gstin_resolution_status')),
        sa.ForeignKeyConstraint(['tenant_id', 'vendor_id'], ['vendors.tenant_id', 'vendors.id'], name=op.f('fk_purchase_invoices_tenant_vendor'), ondelete='RESTRICT'),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_purchase_invoices_tenant_id_id')),
    )
    op.create_index(op.f('ix_purchase_invoices_candidate_identity'), 'purchase_invoices', ['tenant_id', 'vendor_id', 'normalized_vendor_invoice_no', 'invoice_date'], unique=False)
    op.create_index(op.f('ix_purchase_invoices_tenant_cost_center'), 'purchase_invoices', ['tenant_id', 'cost_center_id'], unique=False)
    op.create_index(op.f('ix_purchase_invoices_tenant_due_status'), 'purchase_invoices', ['tenant_id', 'payment_status', 'due_date'], unique=False)
    op.create_index(op.f('ix_purchase_invoices_tenant_id'), 'purchase_invoices', ['tenant_id'], unique=False)

    op.create_table(
        'vendor_payment_allocations',
        sa.Column('bank_transaction_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('purchase_invoice_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('allocated_amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('matching_method', sa.String(length=64), nullable=False),
        sa.Column('matching_status', sa.String(length=32), server_default='proposed_needs_review', nullable=False),
        sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('confirmed_by', sa.String(length=100), nullable=True),
        sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("matching_status IN ('confirmed', 'proposed_needs_review', 'rejected')", name=op.f('ck_vendor_payment_allocations_valid_allocation_matching_status')),
        sa.ForeignKeyConstraint(['tenant_id', 'bank_transaction_id'], ['bank_transactions.tenant_id', 'bank_transactions.id'], name=op.f('fk_vendor_pmt_alloc_tenant_bank_txn'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_vendor_payment_allocations_tenant_id_tenants'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_payment_allocations')),
        sa.CheckConstraint('allocated_amount > 0', name=op.f('ck_vendor_payment_allocations_allocated_amount_positive')),
        sa.ForeignKeyConstraint(['tenant_id', 'purchase_invoice_id'], ['purchase_invoices.tenant_id', 'purchase_invoices.id'], name=op.f('fk_vendor_pmt_alloc_tenant_invoice'), ondelete='RESTRICT'),
        sa.UniqueConstraint('tenant_id', 'bank_transaction_id', 'purchase_invoice_id', name=op.f('uq_vendor_payment_allocations_pair')),
    )
    op.create_index(op.f('ix_vendor_payment_allocations_bank_txn'), 'vendor_payment_allocations', ['tenant_id', 'bank_transaction_id'], unique=False)
    op.create_index(op.f('ix_vendor_payment_allocations_invoice'), 'vendor_payment_allocations', ['tenant_id', 'purchase_invoice_id'], unique=False)
    op.create_index(op.f('ix_vendor_payment_allocations_status'), 'vendor_payment_allocations', ['tenant_id', 'matching_status'], unique=False)
    op.create_index(op.f('ix_vendor_payment_allocations_tenant_id'), 'vendor_payment_allocations', ['tenant_id'], unique=False)

    if op.get_context().dialect.name == 'postgresql':
        for table_name in TENANT_OWNED_TABLES:
            op.execute(f'ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY')
            op.execute(
                f'CREATE POLICY tenant_isolation_{table_name} ON {table_name} '
                "USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid) "
                "WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)"
            )


def downgrade() -> None:
    if op.get_context().dialect.name == 'postgresql':
        for table_name in reversed(TENANT_OWNED_TABLES):
            op.execute(f'DROP POLICY IF EXISTS tenant_isolation_{table_name} ON {table_name}')
            op.execute(f'ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY')

    op.drop_index(op.f('ix_vendor_payment_allocations_tenant_id'), table_name='vendor_payment_allocations')
    op.drop_index(op.f('ix_vendor_payment_allocations_status'), table_name='vendor_payment_allocations')
    op.drop_index(op.f('ix_vendor_payment_allocations_invoice'), table_name='vendor_payment_allocations')
    op.drop_index(op.f('ix_vendor_payment_allocations_bank_txn'), table_name='vendor_payment_allocations')
    op.drop_table('vendor_payment_allocations')
    op.drop_index(op.f('ix_purchase_invoices_tenant_id'), table_name='purchase_invoices')
    op.drop_index(op.f('ix_purchase_invoices_tenant_due_status'), table_name='purchase_invoices')
    op.drop_index(op.f('ix_purchase_invoices_tenant_cost_center'), table_name='purchase_invoices')
    op.drop_index(op.f('ix_purchase_invoices_candidate_identity'), table_name='purchase_invoices')
    op.drop_table('purchase_invoices')
    op.drop_index(op.f('ix_aggregator_settlements_tenant_utr'), table_name='aggregator_settlements')
    op.drop_index(op.f('ix_aggregator_settlements_tenant_payout_date'), table_name='aggregator_settlements')
    op.drop_index(op.f('ix_aggregator_settlements_tenant_outlet_period'), table_name='aggregator_settlements')
    op.drop_index(op.f('ix_aggregator_settlements_tenant_id'), table_name='aggregator_settlements')
    op.drop_table('aggregator_settlements')
    op.drop_index(op.f('ix_petty_cash_transactions_tenant_id'), table_name='petty_cash_transactions')
    op.drop_index(op.f('ix_petty_cash_tenant_outlet_date'), table_name='petty_cash_transactions')
    op.drop_index(op.f('ix_petty_cash_duplicate_fingerprint'), table_name='petty_cash_transactions')
    op.drop_table('petty_cash_transactions')
    op.drop_index(op.f('ix_financial_account_balance_snapshots_tenant_id'), table_name='financial_account_balance_snapshots')
    op.drop_index(op.f('ix_account_balance_snapshots_account_date'), table_name='financial_account_balance_snapshots')
    op.drop_table('financial_account_balance_snapshots')
    op.drop_index(op.f('ix_daily_sales_tenant_outlet_date'), table_name='daily_sales')
    op.drop_index(op.f('ix_daily_sales_tenant_id'), table_name='daily_sales')
    op.drop_index(op.f('ix_daily_sales_tenant_channel_date'), table_name='daily_sales')
    op.drop_table('daily_sales')
    op.drop_index(op.f('ix_cost_centers_tenant_id'), table_name='cost_centers')
    op.drop_index(op.f('ix_cost_centers_parent_outlet'), table_name='cost_centers')
    op.drop_table('cost_centers')
    op.drop_index(op.f('ix_catering_invoices_tenant_status_due'), table_name='catering_invoices')
    op.drop_index(op.f('ix_catering_invoices_tenant_id'), table_name='catering_invoices')
    op.drop_index(op.f('ix_catering_invoices_tenant_event_date'), table_name='catering_invoices')
    op.drop_table('catering_invoices')
    op.drop_index(op.f('ix_cash_upi_variances_tenant_outlet_date'), table_name='cash_upi_variances')
    op.drop_index(op.f('ix_cash_upi_variances_tenant_id'), table_name='cash_upi_variances')
    op.drop_index(op.f('ix_cash_upi_variances_candidate_key'), table_name='cash_upi_variances')
    op.drop_table('cash_upi_variances')
    op.drop_index(op.f('uq_bank_transactions_account_ref_no'), table_name='bank_transactions')
    op.drop_index(op.f('ix_bank_transactions_tenant_utr'), table_name='bank_transactions')
    op.drop_index(op.f('ix_bank_transactions_tenant_id'), table_name='bank_transactions')
    op.drop_index(op.f('ix_bank_transactions_tenant_category'), table_name='bank_transactions')
    op.drop_index(op.f('ix_bank_transactions_tenant_account_date'), table_name='bank_transactions')
    op.drop_table('bank_transactions')
    op.drop_index(op.f('ix_vendors_tenant_status'), table_name='vendors')
    op.drop_index(op.f('ix_vendors_tenant_id'), table_name='vendors')
    op.drop_index(op.f('ix_vendors_tenant_category'), table_name='vendors')
    op.drop_table('vendors')
    op.drop_index(op.f('ix_source_snapshots_tenant_id'), table_name='source_snapshots')
    op.drop_index(op.f('ix_source_snapshots_tenant_as_of'), table_name='source_snapshots')
    op.drop_index(op.f('ix_source_snapshots_batch_type'), table_name='source_snapshots')
    op.drop_table('source_snapshots')
    op.drop_index(op.f('uq_outlets_tenant_zomato_id'), table_name='outlets')
    op.drop_index(op.f('uq_outlets_tenant_upi_mid'), table_name='outlets')
    op.drop_index(op.f('uq_outlets_tenant_swiggy_id'), table_name='outlets')
    op.drop_index(op.f('uq_outlets_tenant_card_mid'), table_name='outlets')
    op.drop_index(op.f('ix_outlets_tenant_name'), table_name='outlets')
    op.drop_index(op.f('ix_outlets_tenant_id'), table_name='outlets')
    op.drop_table('outlets')
    op.drop_index(op.f('ix_import_errors_tenant_id'), table_name='import_errors')
    op.drop_index(op.f('ix_import_errors_raw_row'), table_name='import_errors')
    op.drop_index(op.f('ix_import_errors_batch_severity'), table_name='import_errors')
    op.drop_table('import_errors')
    op.drop_index(op.f('ix_financial_accounts_tenant_type'), table_name='financial_accounts')
    op.drop_index(op.f('ix_financial_accounts_tenant_id'), table_name='financial_accounts')
    op.drop_table('financial_accounts')
    op.drop_index(op.f('ix_reconciliation_matches_tenant_id'), table_name='reconciliation_matches')
    op.drop_index(op.f('ix_reconciliation_matches_source'), table_name='reconciliation_matches')
    op.drop_index(op.f('ix_reconciliation_matches_run_status'), table_name='reconciliation_matches')
    op.drop_table('reconciliation_matches')
    op.drop_index(op.f('ix_raw_import_rows_tenant_status'), table_name='raw_import_rows')
    op.drop_index(op.f('ix_raw_import_rows_tenant_id'), table_name='raw_import_rows')
    op.drop_index(op.f('ix_raw_import_rows_batch_sheet'), table_name='raw_import_rows')
    op.drop_table('raw_import_rows')
    op.drop_index(op.f('ix_reconciliation_runs_tenant_type'), table_name='reconciliation_runs')
    op.drop_index(op.f('ix_reconciliation_runs_tenant_id'), table_name='reconciliation_runs')
    op.drop_table('reconciliation_runs')
    op.drop_index(op.f('ix_import_files_tenant_sha256'), table_name='import_files')
    op.drop_index(op.f('ix_import_files_tenant_id'), table_name='import_files')
    op.drop_index(op.f('ix_import_files_batch_id'), table_name='import_files')
    op.drop_table('import_files')
    op.drop_index(op.f('ix_import_batches_tenant_status'), table_name='import_batches')
    op.drop_index(op.f('ix_import_batches_tenant_id'), table_name='import_batches')
    op.drop_index(op.f('ix_import_batches_tenant_created'), table_name='import_batches')
    op.drop_table('import_batches')
    op.drop_table('tenants')
