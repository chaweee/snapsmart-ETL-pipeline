-- Demo target only. This creates a NOLOGIN permission role, not a credential.
-- Apply once after the two analytics migrations; it intentionally fails if the
-- role already exists. An administrator must provision and authorize a
-- separate login securely before the application can actually use this role.
BEGIN;

CREATE ROLE snapsmart_etl_loader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
GRANT USAGE ON SCHEMA analytics TO snapsmart_etl_loader;
GRANT SELECT, INSERT, UPDATE ON analytics.bookings, analytics.payments,
  analytics.load_logs TO snapsmart_etl_loader;
GRANT INSERT ON analytics.load_quarantine_records TO snapsmart_etl_loader;
GRANT USAGE ON SEQUENCE analytics.load_quarantine_records_quarantine_id_seq
  TO snapsmart_etl_loader;

COMMIT;
