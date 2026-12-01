# Stage 3: loading the demo batch

This document describes what the current implementation actually does. Items
marked as gaps are not yet implemented and must not be presented as complete.

## Scope and target

The demo uses one Supabase PostgreSQL project, separate from the original
SnapSmart project. Its `public` schema contains seeded demo source tables;
its `analytics` schema contains the target. These are separate schemas in
the same database, not separate databases or projects. The target supports
cleaned booking and payment-summary analysis. No dashboard is implemented.

`python main.py` exports the source, extracts a full snapshot, transforms it,
then loads the approved handover. Runs are on demand; no scheduler is set up.
The input is `output/batches/<batch-id>/transformed/handover_manifest.json`
and its two named CSVs. Batch ID is the extraction UUID; every transformation
execution receives a separate UUID recorded in the report and manifest. The
batch window is the full snapshot, not a
date range. Stage 1's paginated API reads are not transactionally consistent
across tables; freeze source writes during the demo.

## Target tables and load order

The current design is a simplified relational model, not a star schema:

| Order | Table | Purpose and keys | Write logic |
| --- | --- | --- | --- |
| 1 | `analytics.bookings` | One row per booking; `booking_id` UUID primary key. Required client name, date, status and batch ID; package ID is optional. | Row-by-row parameterized upsert on `booking_id`; overwrites changed values (Type 1). |
| 2 | `analytics.payments` | One payment summary per booking; `payment_id` UUID primary key; `booking_id` unique foreign key to bookings. Required amounts and batch ID; total and down payment cannot be negative. | Row-by-row parameterized upsert on `payment_id`; overwrites changed values (Type 1). |

An unmatched booking reference is rejected by the foreign key; there is no
Unknown member. `remaining_balance` can be negative for overpayments.
Full source snapshots are loaded using upserts; rows absent from a later
snapshot are **not deleted or soft-deleted**. There is no SCD Type 2 history.

`analytics.load_logs` records batch and per-table load results and
`analytics.load_quarantine_records` stores a rejected transformed record on
supported constraint failures. The table relationships are bookings (1) to
payments (0..1).

## Validation and transaction handling

Stage 2 produces an APPROVED manifest only when its quality report passes;
otherwise it marks MANUAL REVIEW and the pipeline stops before load. Before
connecting, the loader checks approval, required file names, SHA-256 hashes,
CSV headers and row counts, required values, unique IDs, a one-to-one booking
to payment-summary relationship, and exact financial totals. It also checks target
column names/types and current-role privileges. It does **not** yet check
actual free disk capacity or every table constraint before loading. The CLI
compares `pg_database_size(current_database())` plus a configured reserve
against `SUPABASE_TARGET_MAX_DB_BYTES`; it stops if the setting is missing,
invalid, or the size plus reserve exceeds the configured limit. The reserve
is an allowance, not a prediction or guarantee of enough storage.

The loader serializes loads with a PostgreSQL transaction-level advisory lock,
rejects a previously successful batch, then upserts bookings before summaries
in one transaction. Before commit, it checks batch row counts and payment
amount sums against the manifest. The database enforces primary keys, the
booking foreign key, required columns, and monetary constraints. A write or
reconciliation error rolls back the transaction. All these checks are treated
as critical. The decision engine returns APPROVED when all checks pass,
REJECTED for a failed critical check, and MANUAL REVIEW for a failed warning;
both non-approved decisions abort the transaction. The current post-load
checks are all critical, so they do not currently produce MANUAL REVIEW.
Stage 2 separately produces MANUAL REVIEW when its quality checks fail.

| Check | When | Severity / response |
| --- | --- | --- |
| Manifest approval, file hashes, headers, counts, key and relationship checks | Pre-load | Critical: stop before target writes |
| Target columns/types and current-role privileges | Pre-load | Critical: stop before load transaction |
| Current database size plus configured reserve | Pre-load | Critical: stop if limit is missing, invalid or exceeded |
| Successful duplicate batch | Pre-load, inside transaction and advisory lock | Critical: refuse rerun |
| Batch counts, payment amount sums, required fields and booking references | Before commit | Critical: rollback on mismatch |
| Primary keys, foreign key, required fields, amount constraints | During writes | Critical: database error rolls back transaction |

For a successful target batch, received transformed records equal inserted
plus updated records, with zero load-level rejected records. Any row failure
rolls back the entire batch; quarantine records identify a failing row but
are not counted as successfully loaded. The Stage 2 quality report separately
reconciles source records as accepted plus rejected, per source table.

On success, `analytics.load_logs` records the run UUID, batch and
transformation IDs, window, input counts, timestamps, status, code version
and reconciliation summary. Per-table rows also record inserted and updated
counts, using PostgreSQL's `xmax` result from each upsert. The batch row has
combined received counts; its insert/update breakdown is not measured.
After a load transaction fails, the CLI attempts to record a separate
ROLLED_BACK log; operational connection errors are marked FAILED because the
commit outcome can be uncertain. An unavailable connection can prevent either
log from being written. Its start timestamp is
read from the database clock immediately after preflight, and its end is when
the failure is logged, after rollback. Its duration includes rollback but not
connection or preflight time.
Connection/preflight failures
are not persisted. For a PostgreSQL integrity error during an individual row
write, the CLI separately attempts to store the first offending row, its table,
record number and SQLSTATE in quarantine after rollback. This is best effort:
a connection failure or insufficient permissions can prevent logging or
quarantine. Data, including potential personal information, is stored in the
payload, so database access must be restricted. Other errors do not necessarily
identify an individual record and are not quarantined.

The log primary key is `(run_id, table_name)` and the quarantine primary key
is `quarantine_id`. Both store `batch_id` as UUID for lineage. Logs include
UTC timestamps, counts, status, validation JSON, an error type and the code
version string. Quarantine includes JSON payload, reason, resolution flag and
creation timestamp. These support monitoring and manual investigation; they
do not currently provide automatic cleanup, resolution or full error coverage.
The `snapsmart_etl_loader` NOLOGIN role is defined by the role migration with
limited schema/table permissions. The loader uses whichever PostgreSQL login
is configured; provisioning a login and assigning this role is an admin task,
and the existing connection is not automatically switched to the new role.

The CLI also appends JSON lines to `logs/load/load_<batch_id>.log` with UTC
timestamp, batch/run IDs, STARTED/SUCCESS/FAILED and error type. It does not
write connection strings or row contents. Missing DSNs and invalid manifests
are rejected before a run ID is created and are not recorded there. If local
logging fails the CLI warns but continues. Local log files are Git-ignored and
retained until an operator removes them; no automatic retention enforcement or
Windows access-control configuration exists. Restrict the project folder and
database to authorized team members and back up logs according to team policy.

The team operator should retain logs and quarantine records for at least 90
days, control access using database roles and operating-system ACLs, and back
up before deleting anything. These are operational responsibilities, not
automated guarantees. Quarantine payloads can contain client data; use only
synthetic data for this demo and never commit logs or credentials.

A successful batch cannot be reloaded using the same batch ID. Failed batches
can be retried with the same handover, subject to the same checks; there is no
`--force` option. A new pipeline run creates a new batch and upserts the same
business keys rather than duplicating target rows. Concurrent loads outside
this loader do not respect its advisory lock automatically.

## Common problems and mitigation

| Problem | Current response | Operator action |
| --- | --- | --- |
| Source or target unavailable | Known transient target connection errors are retried at most twice before any writes; other errors fail. Local load log exists only after a valid handover and DSN | Check network and local credentials; do not share secrets; retry manually if needed |
| Handover not approved or artifact changed | Load stops before database writes | Review Stage 2 report or regenerate the batch |
| Missing target schema or permissions | Preflight stops | Apply reviewed target migrations and grant intended access |
| Duplicate successful batch | Load stops | Do not force it; a new extraction generates a new batch |
| Constraint or reconciliation failure | Transaction rolls back; failed log and quarantine are best effort | Review protected logs/quarantine, correct data and rerun |
| Source changes during paginated export | Cross-table snapshot may be inconsistent | Freeze demo source writes while extracting |

Connection retry is limited to PostgreSQL SQLSTATE class `08` or an underlying
OS network error, with up to three attempts and 1/2-second backoff. Ambiguous
connection errors and data/schema/authorization errors are not automatically
retried. Once a load transaction begins, the loader does not automatically
retry: a lost connection near commit can leave the outcome uncertain. Check the
target and batch success log before manually retrying the same handover.

## Verification and current gaps

The presentation demo was loaded successfully: 50 source bookings and 50
source payment transactions yielded 50 target bookings and 50 payment summaries
with no orphan summaries. The 50 demo source client names have intentional
extra spaces or tabs; the loaded target names use normalized single spaces.
Eight source bookings have missing optional package IDs, preserved as NULL in
the target; missing required names cause quarantine and REVIEW instead. This is
a demonstration of whitespace and optional missing values, not a claim that the batch contains every
kind of dirty data. The dataset starts with `demo/seed.sql`, followed once by
`demo/seed_additional_14.sql` and `demo/seed_presentation_50.sql`.
Payment transactions and summaries have different
granularity, so their counts must not generally be equated. The Stage 2 report
reconciles source transaction counts; the manifest and loader reconcile
transformed output counts and financial totals.

Opt-in PostgreSQL integration tests verify that duplicate successful batches
are blocked and an induced foreign-key violation rolls back parent writes.
See the README for the command. SQL view alignment, persistent rollback status,
actual free-disk and organization-quota checks, least-privilege login provisioning, automatic retention enforcement,
comprehensive quarantine handling,
recovery flags, and a dashboard are not implemented or verified. The tests
do not demonstrate those features.
