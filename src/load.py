"""Validate and atomically load an approved Stage 2 handover into PostgreSQL."""

import argparse
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import os
from pathlib import Path
import time
from uuid import UUID, uuid4


CONTRACT = {
    'transformed_bookings.csv': ['booking_id', 'client_name', 'event_date', 'package_id', 'booking_status'],
    'transformed_payments.csv': ['payment_id', 'booking_id', 'down_payment', 'remaining_balance', 'total_amount'],
}
TARGET_COLUMNS = {
    'bookings': {'booking_id': 'uuid', 'client_name': 'text', 'event_date': 'date',
                 'package_id': 'text', 'booking_status': 'text', 'batch_id': 'uuid'},
    'payments': {'payment_id': 'uuid', 'booking_id': 'uuid', 'down_payment': 'numeric',
                 'remaining_balance': 'numeric', 'total_amount': 'numeric', 'batch_id': 'uuid'},
}
LOCAL_LOG_DIR = Path(__file__).resolve().parents[1] / 'logs' / 'load'


class DatabaseSizeError(ValueError):
    """Configured database-size guard failed before target writes."""


def append_local_log(directory, batch_id, run_id, event, error_code=None):
    """Append metadata only; never include connection details or record payloads."""
    batch_id = str(UUID(batch_id))
    run_id = str(UUID(run_id))
    if event not in {'STARTED', 'SUCCESS', 'FAILED'}:
        raise ValueError('Invalid load log event')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    entry = {'timestamp_utc': datetime.now(timezone.utc).isoformat(),
             'batch_id': batch_id, 'run_id': run_id, 'event': event}
    if error_code:
        entry['error_code'] = error_code
    path = directory / f'load_{batch_id}.log'
    # The mode restricts newly created files on POSIX; Windows uses directory ACLs.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as file:
        file.write(json.dumps(entry) + '\n')


def try_local_log(batch_id, run_id, event, error_code=None):
    try:
        append_local_log(LOCAL_LOG_DIR, batch_id, run_id, event, error_code)
    except (OSError, ValueError):
        print('Warning: unable to write local load log.')


def validate_target_rows(tables):
    """Reject invalid keys and required fields without changing transformed data."""
    bookings = tables['transformed_bookings.csv']
    payments = tables['transformed_payments.csv']
    booking_ids = set()
    payment_ids = set()
    payment_bookings = set()
    for row in bookings:
        if any(not row[column].strip() for column in ('booking_id', 'client_name', 'event_date', 'booking_status')):
            raise ValueError('Bookings contain a missing required value')
        key = str(UUID(row['booking_id']))
        if key in booking_ids:
            raise ValueError('Duplicate booking key')
        booking_ids.add(key)
    for row in payments:
        if any(not row[column].strip() for column in CONTRACT['transformed_payments.csv']):
            raise ValueError('Payment summaries contain a missing required value')
        key = str(UUID(row['payment_id']))
        booking_id = str(UUID(row['booking_id']))
        if key in payment_ids:
            raise ValueError('Duplicate payment key')
        if booking_id in payment_bookings:
            raise ValueError('Multiple payment summaries for one booking')
        if booking_id not in booking_ids:
            raise ValueError('Payment summary references a missing booking')
        payment_ids.add(key)
        payment_bookings.add(booking_id)
    if payment_bookings != booking_ids:
        raise ValueError('A booking is missing its payment summary')


def load_decision(checks):
    """Classify validation results; an unrecognized severity fails closed."""
    result = 'APPROVED'
    for check in checks.values():
        if check['severity'] not in {'critical', 'warning'}:
            raise ValueError('Unknown validation severity')
        if not check['passed']:
            if check['severity'] == 'critical':
                return 'REJECTED'
            result = 'MANUAL REVIEW'
    return result


def connect_target(dsn, *, attempts=3, wait=time.sleep):
    """Retry only known transient connection failures before any writes occur."""
    import psycopg
    if attempts < 1:
        raise ValueError('Connection attempts must be positive')
    for attempt in range(attempts):
        try:
            return psycopg.connect(dsn, autocommit=True, connect_timeout=10)
        except psycopg.OperationalError as error:
            # SQLSTATE class 08 denotes connection exceptions. Some network
            # failures expose an OSError cause but no SQLSTATE. Authentication,
            # configuration, and ambiguous errors fail immediately.
            state = error.sqlstate or ''
            transient = state.startswith('08') or isinstance(error.__cause__, OSError)
            if not transient or attempt == attempts - 1:
                raise
            wait(2 ** attempt)


def validate_handover(path):
    """Read and validate a manifest and its exact output bytes; return in-memory rows."""
    path = Path(path)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('handover_status') != 'APPROVED':
        raise ValueError('Handover is not APPROVED')
    for key in ('batch_id', 'transformation_run_id'):
        UUID(manifest[key])
    if not manifest.get('batch_window'):
        raise ValueError('Missing batch window')
    if set(manifest['files']) != set(CONTRACT):
        raise ValueError('Handover file list does not match the target contract')
    tables = {}
    for name, columns in CONTRACT.items():
        metadata = manifest['files'][name]
        data = (path.parent / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != metadata['sha256']:
            raise ValueError(f'{name}: checksum mismatch')
        reader = csv.DictReader(io.StringIO(data.decode('utf-8'), newline=''), strict=True)
        if reader.fieldnames != columns:
            raise ValueError(f'{name}: unexpected CSV headers')
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise ValueError(f'{name}: malformed CSV row')
        if type(metadata['row_count']) is not int or len(rows) != metadata['row_count']:
            raise ValueError(f'{name}: row count mismatch')
        tables[name] = rows
    validate_target_rows(tables)
    for column in ('total_amount', 'down_payment', 'remaining_balance'):
        try:
            amounts = [Decimal(row[column]) for row in tables['transformed_payments.csv']]
            expected = Decimal(manifest['financial_sums'][column])
            if not expected.is_finite() or any(not amount.is_finite() for amount in amounts):
                raise ValueError(f'{column}: non-finite amount')
            if sum(amounts, Decimal('0.00')) != expected:
                raise ValueError(f'{column}: aggregate mismatch')
        except (InvalidOperation, TypeError):
            raise ValueError(f'{column}: invalid amount') from None
    return manifest, tables


def check_target(connection):
    """Check the target's table contract and current role's required privileges."""
    with connection.cursor() as cursor:
        cursor.execute("""SELECT table_name, column_name, data_type
            FROM information_schema.columns WHERE table_schema = 'analytics'
            AND table_name IN ('bookings', 'payments')""")
        found = {}
        for table, column, data_type in cursor.fetchall():
            found.setdefault(table, {})[column] = data_type
        for table, columns in TARGET_COLUMNS.items():
            for column, data_type in columns.items():
                if found.get(table, {}).get(column) != data_type:
                    raise ValueError(f'Target schema mismatch: analytics.{table}.{column}')
        cursor.execute("SELECT has_schema_privilege(current_user, 'analytics', 'USAGE')")
        if not cursor.fetchone()[0]:
            raise ValueError('Target role lacks analytics schema USAGE')
        for table in ('bookings', 'payments', 'load_logs'):
            for privilege in ('SELECT', 'INSERT', 'UPDATE'):
                cursor.execute('SELECT has_table_privilege(current_user, %s, %s)',
                               (f'analytics.{table}', privilege))
                if not cursor.fetchone()[0]:
                    raise ValueError(f'Target role lacks {privilege} on analytics.{table}')


def check_database_size(connection, maximum, reserve):
    """Check configured size headroom; does not measure free disk or org quota."""
    try:
        maximum, reserve = int(maximum), int(reserve)
    except (ValueError, TypeError):
        raise DatabaseSizeError('Set valid database size limit and reserve in bytes') from None
    if maximum <= 0 or reserve <= 0 or reserve >= maximum:
        raise DatabaseSizeError('Database size limit must exceed the positive reserve')
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_database_size(current_database())')
        size = cursor.fetchone()[0]
    if size + reserve > maximum:
        raise DatabaseSizeError('Database size is too close to the configured limit')
    return {'database_bytes': size, 'limit_bytes': maximum, 'reserve_bytes': reserve}


def execute_row(cursor, sql, params, table, record_number, row):
    """Attach the offending record only to PostgreSQL integrity errors."""
    import psycopg
    try:
        cursor.execute(sql, params)
    except psycopg.IntegrityError as error:
        error.load_record = (table, record_number, dict(row))
        raise


def load_batch(connection, manifest, tables, run_id=None):
    """Upsert a batch atomically, verify it before commit, and reject duplicate batches.

    The caller owns the connection. Failed transactions leave no target writes.
    """
    batch_id = manifest['batch_id']
    run_id = run_id or str(uuid4())
    bookings = tables['transformed_bookings.csv']
    payments = tables['transformed_payments.csv']
    with connection.transaction():
        with connection.cursor() as cursor:
            # Serialize loads so duplicate checks and batch-level reconciliation are safe.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext('snapsmart-stage3-load'))")
            cursor.execute("SELECT 1 FROM analytics.load_logs WHERE batch_id = %s AND status = 'SUCCESS' LIMIT 1", (batch_id,))
            if cursor.fetchone():
                raise ValueError('Batch has already been successfully loaded')
            cursor.execute("""INSERT INTO analytics.load_logs
                (run_id, transformation_run_id, batch_id, batch_window, table_name,
                 load_type, load_start_ts, records_received, status, load_code_version)
                VALUES (%s, %s, %s, %s, %s, 'UPSERT', now(), %s, 'RUNNING', 'stage3-v1')""",
                (run_id, manifest['transformation_run_id'], batch_id, manifest['batch_window'],
                 'batch', len(bookings) + len(payments)))
            counts = {'bookings': {'inserted': 0, 'updated': 0},
                      'payments': {'inserted': 0, 'updated': 0}}
            for number, row in enumerate(bookings, 1):
                execute_row(cursor, """INSERT INTO analytics.bookings
                    (booking_id, client_name, event_date, package_id, booking_status, batch_id)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (booking_id) DO UPDATE SET client_name = EXCLUDED.client_name,
                    event_date = EXCLUDED.event_date, package_id = EXCLUDED.package_id,
                    booking_status = EXCLUDED.booking_status, batch_id = EXCLUDED.batch_id
                    RETURNING (xmax = 0)""",
                    (row['booking_id'], row['client_name'], row['event_date'], row['package_id'] or None,
                     row['booking_status'], batch_id), 'bookings', number, row)
                counts['bookings']['inserted' if cursor.fetchone()[0] else 'updated'] += 1
            for number, row in enumerate(payments, 1):
                execute_row(cursor, """INSERT INTO analytics.payments
                    (payment_id, booking_id, down_payment, remaining_balance, total_amount, batch_id)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (payment_id) DO UPDATE SET booking_id = EXCLUDED.booking_id,
                    down_payment = EXCLUDED.down_payment, remaining_balance = EXCLUDED.remaining_balance,
                    total_amount = EXCLUDED.total_amount, batch_id = EXCLUDED.batch_id
                    RETURNING (xmax = 0)""",
                    (row['payment_id'], row['booking_id'], row['down_payment'], row['remaining_balance'],
                      row['total_amount'], batch_id), 'payments', number, row)
                counts['payments']['inserted' if cursor.fetchone()[0] else 'updated'] += 1
            checks = {}
            def record_check(name, passed, severity='critical'):
                checks[name] = {'passed': passed, 'severity': severity}

            cursor.execute('SELECT count(*) FROM analytics.bookings WHERE batch_id = %s', (batch_id,))
            record_check('booking_count', cursor.fetchone()[0] == len(bookings))
            cursor.execute('''SELECT count(*), COALESCE(sum(total_amount), 0),
                COALESCE(sum(down_payment), 0), COALESCE(sum(remaining_balance), 0)
                FROM analytics.payments WHERE batch_id = %s''', (batch_id,))
            result = cursor.fetchone()
            expected = manifest['financial_sums']
            record_check('payment_count', result[0] == len(payments))
            for index, column in enumerate(('total_amount', 'down_payment', 'remaining_balance'), 1):
                record_check(f'{column}_total', result[index] == Decimal(expected[column]))
            cursor.execute("""SELECT count(*) FROM analytics.bookings
                WHERE batch_id = %s AND (booking_id IS NULL OR client_name IS NULL
                OR event_date IS NULL OR booking_status IS NULL)""", (batch_id,))
            record_check('booking_required_fields', cursor.fetchone()[0] == 0)
            cursor.execute("""SELECT count(*) FROM analytics.payments p
                LEFT JOIN analytics.bookings b ON b.booking_id = p.booking_id
                WHERE p.batch_id = %s AND (p.payment_id IS NULL OR p.booking_id IS NULL
                OR p.down_payment IS NULL OR p.remaining_balance IS NULL
                OR p.total_amount IS NULL OR b.booking_id IS NULL)""", (batch_id,))
            record_check('payment_required_fields_and_references', cursor.fetchone()[0] == 0)
            decision = load_decision(checks)
            if decision != 'APPROVED':
                failed = ', '.join(name for name, check in checks.items() if not check['passed'])
                raise ValueError(f'{decision}: post-load checks failed: {failed}')
            for table, rows in [('bookings', bookings), ('payments', payments)]:
                metrics = counts[table]
                if metrics['inserted'] + metrics['updated'] != len(rows):
                    raise ValueError(f'{table}: write count reconciliation failed')
                cursor.execute("""INSERT INTO analytics.load_logs
                    (run_id, transformation_run_id, batch_id, batch_window, table_name,
                     load_type, load_start_ts, load_end_ts, load_duration_sec,
                     records_received, records_inserted, records_updated, records_rejected,
                     status, pre_load_result, post_load_result, load_code_version)
                    VALUES (%s, %s, %s, %s, %s, 'UPSERT', transaction_timestamp(),
                            clock_timestamp(), EXTRACT(EPOCH FROM (clock_timestamp() - transaction_timestamp())),
                            %s, %s, %s, 0, 'SUCCESS', %s::jsonb, %s::jsonb, 'stage3-v1')""",
                    (run_id, manifest['transformation_run_id'], batch_id, manifest['batch_window'],
                     table, len(rows), metrics['inserted'], metrics['updated'],
                     json.dumps({'handover': 'APPROVED'}), json.dumps({'reconciled': True})))
            cursor.execute("""UPDATE analytics.load_logs SET status = 'SUCCESS',
                load_end_ts = clock_timestamp(), load_duration_sec = EXTRACT(EPOCH FROM (clock_timestamp() - load_start_ts)),
                post_load_result = %s::jsonb WHERE run_id = %s AND table_name = 'batch'""",
                (json.dumps({'decision': decision, 'checks': checks, 'bookings': len(bookings),
                             'payments': len(payments), 'reconciled': True}), run_id))
    return run_id


def log_failed_load(connection, manifest, tables, run_id, error_code, started_at,
                    status='ROLLED_BACK'):
    """Record a failed attempt separately, after the data transaction rolled back.

    This is best-effort: a lost connection or missing permissions may prevent it.
    Error messages and record payloads are deliberately not stored.
    """
    if status not in {'ROLLED_BACK', 'FAILED'}:
        raise ValueError('Invalid failed load status')
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute("""INSERT INTO analytics.load_logs
                (run_id, transformation_run_id, batch_id, batch_window, table_name,
                 load_type, load_start_ts, load_end_ts, records_received, status,
                 error_code, load_code_version)
                 VALUES (%s, %s, %s, %s, 'batch', 'UPSERT', %s,
                        clock_timestamp(), %s, %s, %s, 'stage3-v1')""",
                (run_id, manifest['transformation_run_id'], manifest['batch_id'],
                 manifest['batch_window'], started_at, sum(len(rows) for rows in tables.values()), status, error_code))
            cursor.execute("""UPDATE analytics.load_logs SET load_duration_sec =
                GREATEST(0, EXTRACT(EPOCH FROM (load_end_ts - load_start_ts)))
                WHERE run_id = %s AND table_name = 'batch'""", (run_id,))


def quarantine_failed_record(connection, manifest, run_id, error):
    """Store the rejected transformed record in a separate post-rollback transaction."""
    record = getattr(error, 'load_record', None)
    if record is None:
        return False
    table, number, row = record
    # SQLSTATE describes the failure without leaking server messages or credentials.
    reason = f'PostgreSQL constraint violation (SQLSTATE {error.sqlstate or "unknown"})'
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute("""INSERT INTO analytics.load_quarantine_records
                (run_id, batch_id, table_name, record_number, raw_payload, rejection_reason)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s)""",
                (run_id, manifest['batch_id'], table, number, json.dumps(row), reason))
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path, help='Path to handover_manifest.json')
    parser.add_argument('--validate-only', action='store_true', help='Check handover without connecting to the target')
    args = parser.parse_args(argv)
    try:
        manifest, tables = validate_handover(args.manifest)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, csv.Error) as error:
        parser.exit(1, f'Handover validation failed: {error}\n')
    if args.validate_only:
        print(f"Batch {manifest['batch_id']}: handover valid; no database writes performed")
        return 0
    from dotenv import load_dotenv
    import psycopg
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    dsn = os.getenv('SUPABASE_TARGET_DSN', '').strip()
    if not dsn:
        parser.exit(1, 'Set SUPABASE_TARGET_DSN in local .env; do not share credentials.\n')
    run_id = str(uuid4())
    try_local_log(manifest['batch_id'], run_id, 'STARTED')
    try:
        with connect_target(dsn) as connection:
            check_target(connection)
            capacity = check_database_size(
                connection, os.getenv('SUPABASE_TARGET_MAX_DB_BYTES', ''),
                os.getenv('SUPABASE_TARGET_DB_RESERVE_BYTES', '50000000'))
            print(f"Database size check: {capacity['database_bytes']} bytes; "
                  f"configured limit {capacity['limit_bytes']} bytes; "
                  f"reserve {capacity['reserve_bytes']} bytes (not free disk space)")
            with connection.cursor() as cursor:
                cursor.execute('SELECT clock_timestamp()')
                started_at = cursor.fetchone()[0]
            try:
                load_batch(connection, manifest, tables, run_id)
            except (psycopg.Error, ValueError) as error:
                try:
                    # A lost connection may leave commit outcome uncertain; do
                    # not claim rollback in that case.
                    status = 'FAILED' if isinstance(error, psycopg.OperationalError) else 'ROLLED_BACK'
                    log_failed_load(connection, manifest, tables, run_id, type(error).__name__, started_at, status)
                except psycopg.Error:
                    print('Warning: unable to persist failure log; check connection and permissions.')
                try:
                    quarantine_failed_record(connection, manifest, run_id, error)
                except psycopg.Error:
                    print('Warning: unable to quarantine the rejected record.')
                raise
    except (psycopg.Error, ValueError) as error:
        # Do not print connection errors, which may contain connection details.
        try_local_log(manifest['batch_id'], run_id, 'FAILED', type(error).__name__)
        if isinstance(error, DatabaseSizeError):
            parser.exit(1, f'Database size check failed: {error}\n')
        parser.exit(1, f'Load failed ({type(error).__name__}); check target and batch before retrying.\n')
    try_local_log(manifest['batch_id'], run_id, 'SUCCESS')
    print(f"Batch {manifest['batch_id']} loaded successfully; load run {run_id}")
    print(f"Verified target batch: {len(tables['transformed_bookings.csv'])} bookings, "
          f"{len(tables['transformed_payments.csv'])} payment summaries")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
