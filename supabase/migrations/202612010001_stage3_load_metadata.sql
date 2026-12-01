-- Apply after 202611040001_create_analytics_tables.sql in the target project.
-- Stage 2 outputs bookings and one payment summary per booking, not packages.
BEGIN;

ALTER TABLE analytics.bookings ADD COLUMN batch_id uuid NOT NULL;
ALTER TABLE analytics.payments ADD COLUMN batch_id uuid NOT NULL;

CREATE TABLE analytics.load_logs (
  run_id uuid NOT NULL,
  transformation_run_id uuid NOT NULL,
  batch_id uuid NOT NULL,
  batch_window text NOT NULL,
  table_name text NOT NULL,
  load_type text NOT NULL,
  load_start_ts timestamptz NOT NULL,
  load_end_ts timestamptz,
  load_duration_sec numeric(12, 3) CHECK (load_duration_sec >= 0),
  records_received integer NOT NULL DEFAULT 0 CHECK (records_received >= 0),
  -- NULL means the loader did not measure inserted/updated breakdown.
  records_inserted integer CHECK (records_inserted >= 0),
  records_updated integer CHECK (records_updated >= 0),
  records_rejected integer NOT NULL DEFAULT 0 CHECK (records_rejected >= 0),
  status text NOT NULL,
  pre_load_result jsonb,
  post_load_result jsonb,
  error_code text,
  error_message text,
  load_code_version text NOT NULL,
  PRIMARY KEY (run_id, table_name)
);

CREATE INDEX load_logs_batch_id_idx ON analytics.load_logs (batch_id);

CREATE TABLE analytics.load_quarantine_records (
  quarantine_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id uuid NOT NULL,
  batch_id uuid NOT NULL,
  table_name text NOT NULL,
  record_number integer CHECK (record_number > 0),
  raw_payload jsonb NOT NULL,
  rejection_reason text NOT NULL,
  is_resolved boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX load_quarantine_batch_id_idx ON analytics.load_quarantine_records (batch_id);

COMMIT;
