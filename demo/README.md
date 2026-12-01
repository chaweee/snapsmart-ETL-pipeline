# Demo source database

`source_schema.sql` reproduces the four supplied capstone table definitions
and booking snapshot trigger in dependency order. It is a source database
setup, separate from the simplified ETL destination requested in issue #1.

## Apply

1. Open the **new demo-source Supabase project**, then SQL Editor.
2. Paste the contents of `source_schema.sql` and run once.
3. Confirm `profiles`, `packages`, `bookings`, and `payments` appear.

The script runs in one transaction and expects these tables not to exist.
It does not delete or replace existing tables. It requires Supabase's
existing `auth.users` table and does not copy Auth accounts, Storage,
project settings, source RLS policies, or data.

For synthetic data, insert packages before bookings, then payments.
Bookings may leave `client_id`, `preferred_photographer_id`,
`preferred_videographer_id`, and `walk_in_created_by` NULL.
Payments may leave `verified_by` NULL. This allows a database-only demo
without creating Auth accounts. A non-NULL profile ID must reference an
actual user in the new project's `auth.users` table.

## Verify in SQL Editor

```sql
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_name IN ('profiles', 'packages', 'bookings', 'payments')
ORDER BY table_name;

SELECT trigger_name, event_manipulation, action_timing
FROM information_schema.triggers
WHERE event_object_schema = 'public'
  AND event_object_table = 'bookings';
```

Expected: four tables, and `booking_team_requirement_snapshot` as a
`BEFORE INSERT` trigger.

## Source-to-destination mapping

- Source `bookings.id` maps to destination `booking_id` (UUID).
- Source `bookings.status` maps to destination `booking_status`.
- Source payments are individual transactions, potentially many per booking.
- `required_down_payment` is an obligation, not an actual collected payment.
- The destination uses one payment summary per booking. See
  `../docs/02-destination-setup.md` for the agreed payment rules.

## Seed synthetic records

Run `seed.sql` once in the demo-source SQL Editor after the schema script.
It inserts two packages, six bookings (one for each allowed status), and
six payment transactions spanning all four allowed payment statuses.
All bookings are marked `is_test = true`; include these records when
extracting this demo dataset. Profile references remain NULL.

The final verification query should return `demo_bookings = 6`,
`demo_payments = 6`, and `verified_amount = 16000.00`.
Booking 01 has two verified payments totaling 10000; booking 02 has one
verified payment of 6000. Booking 03 has no payments. Other payment
statuses are provided to exercise later transformation decisions, not to
define whether an insufficient payment counts as collected revenue.

The seed uses fixed primary keys and a transaction: rerunning it raises a
duplicate-key error and rolls back the attempted inserts. It does not
overwrite existing records. These are valid source rows; intentionally
malformed CSV fixtures belong to the later validation issue.
# Expanded demo dataset

`bookings.csv` and `payments.csv` are fictional sample inputs containing 50
rows each. Booking names contain three intentional, fixable whitespace
patterns: outer spaces, repeated internal spaces, and tabs.
Eight bookings also have a missing optional `package_id`. Stage 2 preserves
the missing value and Stage 3 loads SQL NULL; it does not invent a value.
Missing required fields, such as `client_name`, are quarantined and put the
batch into REVIEW rather than being silently filled or loaded.
Run `python main.py --demo-files` to extract these local files, transform them,
and load the configured demo target. To produce files without writing to any
database, run `python main.py --demo-files --extract-transform-only`.

The printed batch folder contains `cleaned_bookings.csv`,
`cleaned_payments.csv`, `transformed_bookings.csv`, and
`transformed_payments.csv` under `transformed/`. Open CSV files in Excel;
they are not `.xlsx` workbooks. Use Excel's text import for UUID and timestamp
columns to prevent automatic type changes. Keep the source CSVs unchanged;
Excel may strip spaces or reformat fields if files are saved from Excel.

For the presentation, run `seed_presentation_50.sql` once after the first two
seed scripts. It adds bookings/payments 21–50 and puts leading/trailing spaces
on all 50 demo client names, including repeated internal spaces or tabs.
Stage 2 normalizes these to single spaces. This deliberately fixable issue
demonstrates cleaning without producing rejected records; it is
not a demonstration of every validation rule or of severely corrupt data.
Never run these scripts on the original project.

To show source versus target whitespace clearly after running `python main.py`:

```sql
SELECT '[' || s.client_name || ']' AS source_name,
       '[' || t.client_name || ']' AS cleaned_name,
       length(s.client_name) AS source_length,
       length(t.client_name) AS cleaned_length
FROM public.bookings AS s
JOIN analytics.bookings AS t ON t.booking_id = s.id
ORDER BY s.id
LIMIT 10;
```

After applying `source_schema.sql` and `seed.sql` to the **demo project only**,
`seed_additional_14.sql` adds 14 fictional bookings and 14 payments, bringing
the original seed from 6 to 20 of each. Run it only once; it fails on existing
fixed IDs and rolls back rather than duplicating rows. Never run it against the
original SnapSmart project. Re-extract after seeding to produce a new batch.
