# SnapSmart ETL Pipeline

A Python batch pipeline that extracts fictional SnapSmart bookings and payment
transactions, cleans and validates them, and loads the results into PostgreSQL
on Supabase. It is designed for a classroom demonstration, not production use.

## Pipeline overview

```text
Demo Supabase: public.bookings + public.payments
    -> Extract: data/raw/*.csv + batch snapshot
    -> Transform: cleaned CSVs + payment summaries + quality report
    -> Load: analytics.bookings + analytics.payments
```

The demo uses **one Supabase project and database**, separate from the original
SnapSmart project. The source is in the `public` schema and the target is in
the `analytics` schema. They are separate schemas, not separate databases.

The fictional demo contains 50 bookings and 50 payment transactions. Client
names include extra spaces or tabs; eight optional package IDs are missing.
The transformer normalizes name whitespace and preserves missing optional
package IDs instead of inventing values. Missing required values, invalid
records or duplicates are quarantined for review; a batch with rejected rows
is not automatically loaded.

The target has one payment **summary per booking**, so the number of payment
summaries does not always equal the number of source payment transactions.

## Requirements

- Python 3.11 or later and pip
- A Supabase **demo** project with the source and analytics schemas configured
- A Supabase source URL and server key, plus a PostgreSQL target connection
  string; never put credentials in Git or share them in chat

## Setup

From the repository root:

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env` locally and set `SUPABASE_SOURCE_URL`, `SUPABASE_SOURCE_KEY`, and
`SUPABASE_TARGET_DSN`. Configure `SUPABASE_TARGET_MAX_DB_BYTES` and
`SUPABASE_TARGET_DB_RESERVE_BYTES` for your demo. The `.env` file is ignored by
Git. The configured guard compares current database size with a reference limit;
it does **not** measure actual free disk space or organization billing quota.

For a fresh demo project, apply the source schema and seed scripts in the order
described in [demo/README.md](demo/README.md). Apply the target migrations in
the order described in [destination setup](docs/02-destination-setup.md). Do
not run the demo seed scripts against the original SnapSmart project.

## Run the presentation demo

```powershell
python main.py --guided
```

Press Enter at each prompt:

1. **Extract** the demo Supabase source to `data/raw/` and a batch snapshot.
2. **Transform** the snapshot; the terminal displays a before/after example and
   paths to the cleaned CSVs and quality report.
3. **Load** the approved output into the configured `analytics` target tables.

The load writes to the database. A successful run prints the batch ID and
verified target counts. The CSV files can be opened with Excel, but they are
**CSV files, not `.xlsx` workbooks**. Avoid saving input CSVs from Excel because
it may change spaces, IDs, or dates.

To practice extraction and transformation **without writing to the target**:

```powershell
python main.py --guided --extract-transform-only
```

To use the fictional local `demo/bookings.csv` and `demo/payments.csv` as the
source instead of the Supabase source tables:

```powershell
python main.py --demo-files --guided
```

This still loads into the target unless `--extract-transform-only` is added.
`python main.py` runs all three stages without pauses. Each run makes a new
batch under `output/batches/<batch-id>/`.

## Outputs and validation

| Location | Contents |
| --- | --- |
| `data/raw/` | Raw CSVs exported from the demo source database |
| `output/batches/<batch-id>/extracted.json` | Batch-labelled extraction snapshot |
| `output/batches/<batch-id>/transformed/` | Cleaned and target-ready CSVs, quality report, and handover manifest |
| `analytics.bookings` and `analytics.payments` | Loaded bookings and payment summaries |
| `analytics.load_logs` and `logs/load/` | Database and local load logs |

The loader verifies handover approval, checksums, counts, target schema and
permissions before writing. It upserts bookings before payment summaries in a
single transaction and checks target counts, references and amount totals
before committing. A previously successful batch ID is blocked; a new batch
updates matching IDs instead of creating duplicates. Rows missing from a later
full snapshot are not automatically deleted from the target.

## Tests

```powershell
python -m unittest discover -s tests -v
```

For the opt-in PostgreSQL integration tests against the **demo target only**:

```powershell
$env:SNAPSMART_RUN_DB_TESTS = '1'
python -m unittest discover -s tests -p 'test_load_integration.py' -v
Remove-Item Env:SNAPSMART_RUN_DB_TESTS
```

These tests exercise duplicate-batch rejection and rollback. Never run them
against production.

## Documentation and limitations

- [Demo data and setup](demo/README.md)
- [Extraction and transformation](docs/05-stage-1-and-2.md)
- [Stage 3 loading, validation, recovery and limitations](docs/STAGE_3_DATA_LOAD.md)
- [Target database setup](docs/02-destination-setup.md)

There is no dashboard, automatic scheduler, separate target database, or
automatic log-retention enforcement in the current demo. A restricted NOLOGIN
loader role is provided, but provisioning and using a dedicated login remains
an administrator task. Failure logs and quarantine are best effort if the
database connection is unavailable. Do not use real customer data.
