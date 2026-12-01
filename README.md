# SnapSmart ETL pipeline

This project extracts SnapSmart demo bookings and payment transactions,
transforms them into cleaned bookings and per-booking payment summaries, and
loads an approved batch into a separate PostgreSQL/Supabase target.
The source must be a demo copy, not the original capstone database.

## Setup

Install Python 3 and run `python -m pip install -r requirements.txt`. Copy
`.env.example` to `.env` and set the source and target credentials locally;
never commit or share `.env`. See `docs/01-data-source.md` and
`docs/02-destination-setup.md` for source and target setup. The target SQL
migrations must be applied to the demo project in the documented order. Set
`SUPABASE_TARGET_MAX_DB_BYTES` and `SUPABASE_TARGET_DB_RESERVE_BYTES` in `.env`
for the pre-load database-size guard; verify the values against your plan.
The current demo uses separate `public` and `analytics` schemas in one
Supabase project. See `docs/STAGE_3_DATA_LOAD.md` for the load contract and
`docs/05-stage-1-and-2.md` for extraction and transformation.

## Run

```powershell
python main.py
python main.py --guided
python main.py --extract-transform-only
python main.py --demo-files
python main.py --demo-files --extract-transform-only
python src/load.py output/batches/<batch-id>/transformed/handover_manifest.json --validate-only
python src/load.py output/batches/<batch-id>/transformed/handover_manifest.json
python -m unittest discover -s tests -v
```

To verify duplicate-batch rejection and real transaction rollback against the
configured **demo** target, after applying migrations and loading a demo batch:

```powershell
$env:SNAPSMART_RUN_DB_TESTS = '1'
python -m unittest discover -s tests -p 'test_load_integration.py' -v
Remove-Item Env:SNAPSMART_RUN_DB_TESTS
```

The rollback test attempts temporary inserts and deliberately causes a foreign
key error; PostgreSQL must roll back the transaction. Never run it on production.

Replace `<batch-id>` with the ID printed by the pipeline. The first command
runs all three stages; use `--extract-transform-only` to skip database writes.
Use `--guided` to pause before each stage and display the raw and cleaned file
locations for a presentation. Press Enter to continue at each pause.
Use `--demo-files` to read the fictional `demo/bookings.csv` and
`demo/payments.csv` instead of Supabase source tables. The output under
`output/batches/<batch-id>/transformed/` includes cleaned and transformed
CSV files which Excel can open. These are CSV files, not `.xlsx` workbooks.
The standalone load command is for an approved batch that was not loaded yet. Validation
requires an APPROVED manifest and matching hashes, counts, and amount totals.
The loader writes bookings before payment summaries with upserts in one
transaction and checks batch counts and financial totals before commit. A
successfully loaded batch cannot be loaded again. The input is a full snapshot,
but the loader does not delete target rows missing from a later snapshot.

## Current limitations

The initial end-to-end load has been verified against the demo project. Load
metadata contains batch-level and per-table success logs and best-effort
rollback/failure logs;
failures before the load transaction, including connection and preflight failures,
are not logged to the database. Local metadata-only logs record connection and
preflight failures once a valid handover and DSN exist. Failed database logs
record the post-preflight start and the time the failure was logged. Constraint-violating rows
are quarantined on a best-effort basis after rollback; stored payloads can
contain sensitive values, so restrict access. The configured database-size
guard does not measure free disk space or the organization billing quota.
Dedicated-login provisioning is not implemented; a restricted
NOLOGIN role is supplied separately. The loader
checks required target columns/types and current-role privileges before loading.
The optional integration tests exercise a real PostgreSQL transaction, while
the other database tests use mocks. Do not use
this implementation with production data. Stage 3 issues remain open until
their requirements are implemented and verified.
