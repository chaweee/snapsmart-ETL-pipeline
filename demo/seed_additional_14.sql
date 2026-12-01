-- Demo project only; run once after source_schema.sql and seed.sql.
-- Adds fictional bookings 07-20 and one verified payment per new booking.
-- Fixed IDs cause the transaction to fail rather than duplicate data on rerun.
BEGIN;

INSERT INTO public.bookings
  (id, client_name, package_id, event_type, event_date, event_location,
   status, total_amount, required_down_payment, is_test, created_at)
SELECT
  ('10000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid,
  'Demo Client ' || lpad(n::text, 2, '0'),
  'demo-photo', 'Birthday', date '2027-01-01' + (n - 7), 'Demo Venue',
  'Confirmed', 10000, 3000, true, '2026-11-01T08:00:00Z'::timestamptz
FROM generate_series(7, 20) AS n;

INSERT INTO public.payments
  (id, booking_id, amount, method, reference_number, status, created_at, verified_at)
SELECT
  ('20000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid,
  ('10000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid,
  3000, 'demo_transfer', 'DEMO-' || lpad(n::text, 3, '0'), 'Verified',
  '2026-11-02T08:00:00Z'::timestamptz, '2026-11-02T09:00:00Z'::timestamptz
FROM generate_series(7, 20) AS n;

COMMIT;
