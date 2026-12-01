"""Opt-in integration checks against a configured demo target, never production."""

import os
import unittest
from uuid import uuid4

from src.load import load_batch, log_failed_load, quarantine_failed_record


@unittest.skipUnless(os.getenv('SNAPSMART_RUN_DB_TESTS') == '1',
                     'Set SNAPSMART_RUN_DB_TESTS=1 for the demo target integration tests')
class LoadIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from dotenv import load_dotenv
        load_dotenv()
        cls.psycopg = psycopg
        cls.connection = psycopg.connect(os.environ['SUPABASE_TARGET_DSN'], autocommit=True)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def test_duplicate_successful_batch_is_rejected(self):
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT batch_id::text FROM analytics.load_logs WHERE status = 'SUCCESS' LIMIT 1")
            row = cursor.fetchone()
        if not row:
            self.skipTest('No successful demo batch exists yet')
        manifest = {'batch_id': row[0], 'transformation_run_id': row[0], 'batch_window': 'test'}
        with self.assertRaisesRegex(ValueError, 'already been successfully loaded'):
            load_batch(self.connection, manifest,
                       {'transformed_bookings.csv': [], 'transformed_payments.csv': []})

    def test_demo_loader_role_has_restricted_privileges(self):
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT rolcanlogin, rolsuper, rolcreaterole FROM pg_roles WHERE rolname = 'snapsmart_etl_loader'")
            role = cursor.fetchone()
            if role is None:
                self.skipTest('Optional demo loader role migration is not installed')
            self.assertEqual(role, (False, False, False))
            cursor.execute("""SELECT
                has_table_privilege('snapsmart_etl_loader', 'analytics.bookings', 'SELECT'),
                has_table_privilege('snapsmart_etl_loader', 'analytics.bookings', 'INSERT'),
                has_table_privilege('snapsmart_etl_loader', 'analytics.bookings', 'UPDATE'),
                has_table_privilege('snapsmart_etl_loader', 'analytics.bookings', 'DELETE'),
                has_table_privilege('snapsmart_etl_loader', 'analytics.load_quarantine_records', 'INSERT')""")
            self.assertEqual(cursor.fetchone(), (True, True, True, False, True))

    def test_foreign_key_failure_rolls_back_parent_and_log(self):
        batch_id, booking_id, missing_booking = (str(uuid4()) for _ in range(3))
        manifest = {'batch_id': batch_id, 'transformation_run_id': batch_id,
                    'batch_window': 'rollback integration test'}
        tables = {
            'transformed_bookings.csv': [{'booking_id': booking_id, 'client_name': 'Rollback Test',
                                           'event_date': '2026-01-01', 'package_id': '',
                                           'booking_status': 'Confirmed'}],
            'transformed_payments.csv': [{'payment_id': str(uuid4()), 'booking_id': missing_booking,
                                           'down_payment': '0.00', 'remaining_balance': '0.00',
                                           'total_amount': '0.00'}],
        }
        with self.assertRaises(self.psycopg.errors.ForeignKeyViolation) as caught:
            load_batch(self.connection, manifest, tables)
        self.assertEqual(caught.exception.load_record[0:2], ('payments', 1))
        with self.connection.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM analytics.bookings WHERE booking_id = %s', (booking_id,))
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute('SELECT count(*) FROM analytics.load_logs WHERE batch_id = %s', (batch_id,))
            self.assertEqual(cursor.fetchone()[0], 0)
        # Verify quarantine against PostgreSQL while rolling back the test's own row.
        with self.assertRaisesRegex(RuntimeError, 'rollback test fixture'):
            with self.connection.transaction():
                self.assertTrue(quarantine_failed_record(self.connection, manifest, batch_id, caught.exception))
                with self.connection.cursor() as cursor:
                    cursor.execute("SELECT clock_timestamp() - interval '5 seconds'")
                    started = cursor.fetchone()[0]
                log_failed_load(self.connection, manifest, tables, batch_id, 'ForeignKeyViolation', started)
                with self.connection.cursor() as cursor:
                    cursor.execute('SELECT table_name, record_number FROM analytics.load_quarantine_records WHERE run_id = %s', (batch_id,))
                    self.assertEqual(cursor.fetchone(), ('payments', 1))
                    cursor.execute('SELECT status, load_start_ts, load_duration_sec FROM analytics.load_logs WHERE run_id = %s', (batch_id,))
                    status, logged_start, duration = cursor.fetchone()
                    self.assertEqual(status, 'ROLLED_BACK')
                    self.assertEqual(logged_start, started)
                    self.assertGreaterEqual(duration, 5)
                raise RuntimeError('rollback test fixture')


if __name__ == '__main__':
    unittest.main()
