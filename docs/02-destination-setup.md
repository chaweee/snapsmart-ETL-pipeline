# Issue #1: Supabase ETL destination

## Deployment status

The owner created a demo Supabase project separate from the original SnapSmart
project. The migrations below were applied there and an end-to-end load was
verified. The demo source is in `public`, while `analytics` contains the
destination tables; both schemas are in the same project and database.

## Apply once

In the **target project** SQL Editor, run these files in order:

1. `supabase/migrations/202611040001_create_analytics_tables.sql`
2. `supabase/migrations/202612010001_stage3_load_metadata.sql`
3. `supabase/migrations/202612010002_create_loader_role.sql`

These migrations expect new, empty destination tables and a new role and run in separate
transactions. They do not load rows. The second migration adds required batch
IDs and audit/quarantine tables; it is intended for an empty target and will
fail if the earlier tables already contain rows. Do not run these on the
source or production project. Existing deployments require a separate,
reviewed migration rather than rerunning these files.

The third migration creates `snapsmart_etl_loader` as a NOLOGIN role with
only the target permissions needed by the loader. It does not create a login,
grant role membership, or change existing connection credentials. A database
administrator must provision a separate login and role membership securely;
until then, a more privileged connection may still be in use. There is no
dashboard reader role because the agreed demo has no dashboard or views.

## Data contract

`analytics.bookings` has one row per source booking:

| Destination | Source |
| --- | --- |
| booking_id | public.bookings.id |
| client_name | public.bookings.client_name |
| event_date | public.bookings.event_date |
| package_id | public.bookings.package_id (nullable) |
| booking_status | public.bookings.status |

`analytics.payments` has **one summary per booking**, including bookings
without payments. Its unique booking foreign key enforces that granularity.

| Destination | Transformation |
| --- | --- |
| payment_id | Source booking UUID, reused as a stable summary ID |
| booking_id | Source booking UUID |
| down_payment | First Verified payment by created_at, then id; zero if none |
| remaining_balance | Booking total minus sum of all Verified payments |
| total_amount | public.bookings.total_amount |

Only `Verified` payments count under this demo contract. Required down
payment is an obligation, not a collected amount. Negative remaining
balances preserve overpayment credits. Include `is_test = true` bookings
for this demo. Cancelled bookings remain available for status reporting;
their balances are arithmetic balances, not automatically collectible debt.

The first-verified-payment rule is a demo convention, not a general inference
about real-world payment intent. Deterministic IDs allow later upserts.

## Verify after applying

```sql
SELECT table_name, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'analytics'
  AND table_name IN ('bookings', 'payments')
ORDER BY table_name, ordinal_position;

SELECT conrelid::regclass AS table_name, conname,
       pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE conrelid IN ('analytics.bookings'::regclass, 'analytics.payments'::regclass)
ORDER BY table_name, conname;
```

Expected: six columns per table including `batch_id`, both primary keys, a
unique payments booking ID, and a foreign key from payments to bookings.
The metadata migration also creates `analytics.load_logs` and
`analytics.load_quarantine_records`. Creating these tables alone does not
implement logging, quarantine, permissions, or loading by themselves.

The custom schema can be accessed through a PostgreSQL connection. If issue
#5 uses the Supabase Data API instead, configure schema exposure and access
grants for the intended server role as part of that connection setup.
