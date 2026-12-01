import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock
from unittest.mock import patch
from decimal import Decimal
from datetime import datetime, timezone

from src.load import (TARGET_COLUMNS, append_local_log, check_database_size, check_target, connect_target, load_batch, load_decision, log_failed_load,
                      quarantine_failed_record, validate_handover, validate_target_rows)
from src.transform import transform


BATCH = '30000000-0000-4000-8000-000000000001'


class HandoverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        snapshot = {'run_id': BATCH, 'extraction_started_utc': '2026-01-01T00:00:00Z',
                    'extraction_mode': 'full', 'records': {'bookings': [], 'payments': []}}
        transform(snapshot, self.directory)
        self.path = self.directory / 'handover_manifest.json'

    def test_approved_empty_handover(self):
        manifest, tables = validate_handover(self.path)
        self.assertEqual(manifest['batch_id'], BATCH)
        self.assertEqual(tables['transformed_bookings.csv'], [])

    def test_local_log_appends_metadata_without_sensitive_payloads(self):
        append_local_log(self.directory, BATCH, BATCH, 'STARTED')
        append_local_log(self.directory, BATCH, BATCH, 'FAILED', 'ValueError')
        path = self.directory / f'load_{BATCH}.log'
        entries = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual([entry['event'] for entry in entries], ['STARTED', 'FAILED'])
        self.assertEqual(entries[1]['error_code'], 'ValueError')
        self.assertNotIn('raw_payload', entries[1])
        with self.assertRaises(ValueError):
            append_local_log(self.directory, '../../bad', BATCH, 'STARTED')

    def test_target_row_checks_reject_missing_keys_and_orphans(self):
        booking = {'booking_id': BATCH, 'client_name': 'Test', 'event_date': '2026-01-01',
                   'package_id': '', 'booking_status': 'Confirmed'}
        payment = {'payment_id': BATCH, 'booking_id': BATCH, 'down_payment': '0.00',
                   'remaining_balance': '0.00', 'total_amount': '0.00'}
        tables = {'transformed_bookings.csv': [booking], 'transformed_payments.csv': [payment]}
        validate_target_rows(tables)
        with self.assertRaisesRegex(ValueError, 'Duplicate booking'):
            validate_target_rows({**tables, 'transformed_bookings.csv': [booking, dict(booking)]})
        with self.assertRaisesRegex(ValueError, 'missing booking'):
            validate_target_rows({**tables, 'transformed_bookings.csv': []})
        with self.assertRaisesRegex(ValueError, 'missing its payment summary'):
            validate_target_rows({**tables, 'transformed_payments.csv': []})
        with self.assertRaisesRegex(ValueError, 'missing required'):
            validate_target_rows({**tables, 'transformed_bookings.csv': [dict(booking, client_name=' ')]})

    def test_rejects_changed_file(self):
        with (self.directory / 'transformed_bookings.csv').open('a') as file:
            file.write('changed')
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            validate_handover(self.path)

    def test_rejects_review_and_mismatched_totals(self):
        manifest = json.loads(self.path.read_text())
        manifest['handover_status'] = 'MANUAL REVIEW'
        self.path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'not APPROVED'):
            validate_handover(self.path)
        manifest['handover_status'] = 'APPROVED'
        manifest['financial_sums']['total_amount'] = '1.00'
        self.path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'aggregate mismatch'):
            validate_handover(self.path)

    def test_loader_commits_only_after_reconciliation(self):
        manifest, tables = validate_handover(self.path)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [None, (0,), (0, Decimal('0'), Decimal('0'), Decimal('0')), (0,), (0,)]
        load_batch(connection, manifest, tables)
        transaction = connection.transaction.return_value
        transaction.__exit__.assert_called_once_with(None, None, None)
        self.assertTrue(any('SUCCESS' in call.args[0] for call in cursor.execute.call_args_list))

    def test_target_schema_and_privileges(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [(table, column, kind) for table, columns in TARGET_COLUMNS.items()
                                        for column, kind in columns.items()]
        cursor.fetchone.return_value = (True,)
        check_target(connection)
        cursor.fetchone.return_value = (False,)
        with self.assertRaisesRegex(ValueError, 'USAGE'):
            check_target(connection)

    def test_target_schema_mismatch_is_rejected(self):
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value.fetchall.return_value = []
        with self.assertRaisesRegex(ValueError, 'schema mismatch'):
            check_target(connection)

    def test_database_size_guard(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (100,)
        result = check_database_size(connection, '500', '50')
        self.assertEqual(result['database_bytes'], 100)
        cursor.fetchone.return_value = (451,)
        with self.assertRaisesRegex(ValueError, 'too close'):
            check_database_size(connection, '500', '50')
        for maximum, reserve in [('', '50'), ('500', '0'), ('500', '500')]:
            with self.assertRaises(ValueError):
                check_database_size(connection, maximum, reserve)

    def test_failed_attempt_has_separate_transaction(self):
        manifest, tables = validate_handover(self.path)
        connection = MagicMock()
        started = datetime(2026, 1, 1, tzinfo=timezone.utc)
        log_failed_load(connection, manifest, tables, BATCH, 'ValueError', started)
        cursor = connection.cursor.return_value.__enter__.return_value
        sql, params = cursor.execute.call_args_list[0].args
        self.assertIn('INSERT INTO analytics.load_logs', sql)
        self.assertEqual(params[-2], 'ROLLED_BACK')
        self.assertEqual(params[-1], 'ValueError')
        self.assertEqual(params[4], started)
        self.assertIn('load_duration_sec', cursor.execute.call_args_list[1].args[0])
        with self.assertRaisesRegex(ValueError, 'Invalid failed load status'):
            log_failed_load(connection, manifest, tables, BATCH, 'ValueError', started, 'SUCCESS')
        connection.transaction.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_quarantine_records_only_tagged_errors(self):
        manifest, _ = validate_handover(self.path)
        connection = MagicMock()
        error = ValueError('not an integrity error')
        self.assertFalse(quarantine_failed_record(connection, manifest, BATCH, error))
        error.load_record = ('payments', 1, {'booking_id': BATCH})
        error.sqlstate = '23503'
        self.assertTrue(quarantine_failed_record(connection, manifest, BATCH, error))
        cursor = connection.cursor.return_value.__enter__.return_value
        params = cursor.execute.call_args.args[1]
        self.assertEqual(params[2:4], ('payments', 1))
        self.assertIn('23503', params[-1])

    def test_loader_rejects_duplicate_and_exits_transaction_with_error(self):
        manifest, tables = validate_handover(self.path)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (1,)
        with self.assertRaisesRegex(ValueError, 'already been successfully loaded'):
            load_batch(connection, manifest, tables)
        transaction = connection.transaction.return_value
        self.assertIs(transaction.__exit__.call_args.args[0], ValueError)

    def test_per_table_logs_count_inserts_and_updates(self):
        manifest, tables = validate_handover(self.path)
        tables['transformed_bookings.csv'] = [{'booking_id': BATCH, 'client_name': 'Test',
                                               'event_date': '2026-01-01', 'package_id': '',
                                               'booking_status': 'Confirmed'}]
        tables['transformed_payments.csv'] = [{'payment_id': BATCH, 'booking_id': BATCH,
                                               'down_payment': '0.00', 'remaining_balance': '0.00',
                                               'total_amount': '0.00'}]
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [None, (True,), (False,), (1,), (1, Decimal('0'), Decimal('0'), Decimal('0')), (0,), (0,)]
        load_batch(connection, manifest, tables)
        booking_write = next(call.args[1] for call in cursor.execute.call_args_list
                             if 'INSERT INTO analytics.bookings' in call.args[0])
        self.assertIsNone(booking_write[3])
        per_table = [call.args[1] for call in cursor.execute.call_args_list
                     if 'transaction_timestamp()' in call.args[0]]
        self.assertEqual([(args[4], args[5:8]) for args in per_table],
                         [('bookings', (1, 1, 0)), ('payments', (1, 0, 1))])

    def test_postload_orphan_rolls_back(self):
        manifest, tables = validate_handover(self.path)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [None, (0,), (0, Decimal('0'), Decimal('0'), Decimal('0')), (0,), (1,)]
        with self.assertRaisesRegex(ValueError, 'REJECTED.*payment_required_fields_and_references'):
            load_batch(connection, manifest, tables)
        self.assertIs(connection.transaction.return_value.__exit__.call_args.args[0], ValueError)

    def test_reconciliation_error_exits_transaction_with_error(self):
        manifest, tables = validate_handover(self.path)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [None, (1,), (0, Decimal('0'), Decimal('0'), Decimal('0')), (0,), (0,)]
        with self.assertRaisesRegex(ValueError, 'REJECTED.*booking_count'):
            load_batch(connection, manifest, tables)
        self.assertIs(connection.transaction.return_value.__exit__.call_args.args[0], ValueError)

    def test_decision_severity(self):
        self.assertEqual(load_decision({'count': {'passed': True, 'severity': 'critical'}}), 'APPROVED')
        self.assertEqual(load_decision({'warning': {'passed': False, 'severity': 'warning'}}), 'MANUAL REVIEW')
        self.assertEqual(load_decision({'count': {'passed': False, 'severity': 'critical'}}), 'REJECTED')
        with self.assertRaisesRegex(ValueError, 'Unknown validation severity'):
            load_decision({'unexpected': {'passed': False, 'severity': 'unknown'}})

    def test_transient_connection_failure_retries_with_limit(self):
        import psycopg
        failure = psycopg.OperationalError('connection failed')
        failure.__cause__ = OSError('network error')
        connection = MagicMock()
        wait = MagicMock()
        with patch('psycopg.connect', side_effect=[failure, failure, connection]) as connect:
            self.assertIs(connect_target('example', wait=wait), connection)
        self.assertEqual(connect.call_count, 3)
        self.assertEqual([call.args[0] for call in wait.call_args_list], [1, 2])

    def test_connection_errors_without_transient_signal_do_not_retry(self):
        import psycopg
        wait = MagicMock()
        with patch('psycopg.connect', side_effect=psycopg.OperationalError('invalid credentials')) as connect:
            with self.assertRaises(psycopg.OperationalError):
                connect_target('example', wait=wait)
        self.assertEqual(connect.call_count, 1)
        wait.assert_not_called()

    def test_transient_connection_retries_stop_after_three_attempts(self):
        import psycopg
        failure = psycopg.OperationalError('connection failed')
        failure.__cause__ = OSError('network error')
        wait = MagicMock()
        with patch('psycopg.connect', side_effect=failure) as connect:
            with self.assertRaises(psycopg.OperationalError):
                connect_target('example', wait=wait)
        self.assertEqual(connect.call_count, 3)
        self.assertEqual(wait.call_count, 2)


if __name__ == '__main__':
    unittest.main()
