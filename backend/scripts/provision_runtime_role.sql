-- Oota CFO: Least-Privilege Runtime Database Role Provisioning
-- Target: Supabase PostgreSQL (run as migration owner / postgres AFTER `alembic upgrade head`).
--
-- IMPORTANT SECURITY RULES:
-- 1. NEVER commit a real password in this file or any documentation.
-- 2. Supply the runtime password via psql variable at execution time:
--      psql "$DATABASE_MIGRATION_URL" -v app_password="<STRONG_RANDOM_PASSWORD>" -f backend/scripts/provision_runtime_role.sql
--    Or execute in a secure SQL editor after replacing :'app_password' with a generated secret.
-- 3. `oota_app_role` has LOGIN + NOBYPASSRLS so PostgreSQL RLS policies are enforced.
-- 4. On Supabase Supavisor Session Pooler, connect as:
--      user = oota_app_role.nysuajsyjuevwmchcvbg

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oota_app_role') THEN
        CREATE ROLE oota_app_role
            WITH LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOREPLICATION
            NOBYPASSRLS;
    ELSE
        ALTER ROLE oota_app_role
            WITH LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOREPLICATION
            NOBYPASSRLS;
    END IF;
END
$$;

-- Set password from psql variable (never hardcoded in repo)
ALTER ROLE oota_app_role WITH PASSWORD :'app_password';

-- Schema access: USAGE only (no CREATE privilege on public)
GRANT USAGE ON SCHEMA public TO oota_app_role;
REVOKE CREATE ON SCHEMA public FROM oota_app_role;

-- Ensure alembic_version remains strictly migration-owner-only
REVOKE ALL ON TABLE alembic_version FROM oota_app_role;

-- Tenants & import workflow tables
GRANT SELECT, INSERT, UPDATE ON TABLE
    tenants,
    import_batches,
    import_files,
    import_errors,
    source_snapshots,
    reconciliation_runs,
    reconciliation_matches,
    vendor_payment_allocations
TO oota_app_role;

-- Financial evidence & audit tables intentionally have NO DELETE privileges
REVOKE DELETE ON TABLE
    import_errors,
    vendor_payment_allocations,
    reconciliation_matches
FROM oota_app_role;

-- Immutable source lineage: insert + read only (no UPDATE/DELETE)
GRANT SELECT, INSERT ON TABLE
    raw_import_rows
TO oota_app_role;

-- Master & canonical financial tables: read/insert/update only (no DELETE)
GRANT SELECT, INSERT, UPDATE ON TABLE
    outlets,
    cost_centers,
    vendors,
    financial_accounts,
    daily_sales,
    catering_invoices,
    aggregator_settlements,
    purchase_invoices,
    petty_cash_transactions,
    cash_upi_variances,
    bank_transactions,
    financial_account_balance_snapshots
TO oota_app_role;

-- Sequence usage if any future serial/identity helpers are added
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO oota_app_role;

COMMIT;
