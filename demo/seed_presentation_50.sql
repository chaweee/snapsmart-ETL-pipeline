-- Demo project only. Run once after seed.sql and seed_additional_14.sql.
-- Adds 30 fictional bookings/payments, then adds removable whitespace to
-- all 50 demo client names to demonstrate Stage 2 cleaning.
-- Fixed IDs and checks fail the entire transaction on an unexpected source.
BEGIN;

DO $$
BEGIN
  IF (SELECT count(*) FROM public.bookings
      WHERE id IN (SELECT ('10000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid
                   FROM generate_series(1, 20) AS n)
        AND is_test = true) <> 20 THEN
    RAISE EXCEPTION 'Expected the first 20 fictional demo bookings';
  END IF;
END $$;

INSERT INTO public.bookings
  (id, client_name, package_id, event_type, event_date, event_location,
   status, total_amount, required_down_payment, is_test, created_at)
SELECT
  ('10000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid,
  'Demo Client ' || lpad(n::text, 2, '0'),
  'demo-photo', 'Birthday', date '2027-02-01' + (n - 21), 'Demo Venue',
  'Confirmed', 10000, 3000, true, '2026-11-01T08:00:00Z'::timestamptz
FROM generate_series(21, 50) AS n;

INSERT INTO public.payments
  (id, booking_id, amount, method, reference_number, status, created_at, verified_at)
SELECT
  ('20000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid,
  ('10000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid,
  3000, 'demo_transfer', 'DEMO-' || lpad(n::text, 3, '0'), 'Verified',
  '2026-11-02T08:00:00Z'::timestamptz, '2026-11-02T09:00:00Z'::timestamptz
FROM generate_series(21, 50) AS n;

-- Whitespace is deliberately fixable, so the approved batch can still load.
UPDATE public.bookings AS b
SET client_name = CASE
  WHEN demo.n % 3 = 0 THEN '  ' || btrim(b.client_name) || '  '
  WHEN demo.n % 3 = 1 THEN '  ' || replace(btrim(b.client_name), ' ', '   ') || '  '
  ELSE chr(9) || replace(btrim(b.client_name), ' ', chr(9)) || chr(9)
END
FROM generate_series(1, 50) AS demo(n)
WHERE b.is_test = true
  AND b.id = ('10000000-0000-4000-8000-' || lpad(demo.n::text, 12, '0'))::uuid;

-- Package is optional in the source contract. Leave eight demo values missing;
-- the pipeline preserves them as missing instead of inventing a package.
UPDATE public.bookings AS b
SET package_id = NULL
FROM generate_series(41, 48) AS demo(n)
WHERE b.is_test = true
  AND b.id = ('10000000-0000-4000-8000-' || lpad(demo.n::text, 12, '0'))::uuid;

COMMIT;
