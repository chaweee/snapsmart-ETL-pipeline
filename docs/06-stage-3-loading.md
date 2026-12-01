# Stage 3: loading the demo batch

## Scope and target

The demo uses one Supabase PostgreSQL project, separate from the original
SnapSmart project. Its `public` schema contains seeded demo source tables;
its `analytics` schema contains the target. These are separate schemas in
the same database, not separate databases or projects. The target supports
cleaned booking and payment-summary analysis. No dashboard is implemented.

`python main.py` exports the source, extracts a full snapshot, transforms it,
then loads the approved handover. Runs are on demand; no scheduler is set up.
The input is `output/batches/<batch-id>/transformed/handover_manifest.json`
and its two named CSVs. Batch ID is the extraction UUID, also currently used
as the transformation run ID. The batch window is the full snapshot, not a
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

`analytics.load_logs` records batch-level load results and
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
available storage capacity or every table constraint before loading.

The loader serializes loads with a PostgreSQL transaction-level advisory lock,
rejects a previously successful batch, then upserts bookings before summaries
in one transaction. Before commit, it checks batch row counts and payment
amount sums against the manifest. The database enforces primary keys, the
booking foreign key, required columns, and monetary constraints. A write or
reconciliation error rolls back the transaction. All these checks are treated
as blocking; there is no separate post-load warning decision engine yet.

On success, `analytics.load_logs` records the run UUID, batch and
transformation IDs, window, input counts, timestamps, status, code version
and reconciliation summary. Per-table rows also record inserted and updated
counts, using PostgreSQL's `xmax` result from each upsert. The batch row has
combined received counts; its insert/update breakdown is not measured.
After a load transaction fails, the CLI attempts to record a separate FAILED
log, but an unavailable connection can prevent this. Its start timestamp is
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

The CLI also appends JSON lines to `logs/load/load_<batch_id>.log` with UTC
timestamp, batch/run IDs, STARTED/SUCCESS/FAILED and error type. It does not
write connection strings or row contents. Missing DSNs and invalid manifests
are rejected before a run ID is created and are not recorded there. If local
logging fails the CLI warns but continues. Local log files are Git-ignored and
retained until an operator removes them; no automatic retention enforcement or
Windows access-control configuration exists. Restrict the project folder and
database to authorized team members and back up logs according to team policy.

A successful batch cannot be reloaded using the same batch ID. Failed batches
can be retried with the same handover, subject to the same checks; there is no
`--force` option. A new pipeline run creates a new batch and upserts the same
business keys rather than duplicating target rows. Concurrent loads outside
this loader do not respect its advisory lock automatically.

## Verification and current gaps

The six-row demo was loaded successfully: 6 source bookings and 6 source
payment transactions yielded 6 target bookings and 6 payment summaries with
no orphan summaries. Payment transactions and summaries have different
granularity, so their counts must not generally be equated. The Stage 2 report
reconciles source transaction counts; the manifest and loader reconcile
transformed output counts and financial totals.

Opt-in PostgreSQL integration tests verify that duplicate successful batches
are blocked and an induced foreign-key violation rolls back parent writes.
See the README for the command. SQL view alignment, persistent rollback status,
storage checks, access-role provisioning, automatic retention enforcement,
comprehensive quarantine handling,
recovery flags, and a dashboard are not implemented or verified. The tests
do not demonstrate those features.
