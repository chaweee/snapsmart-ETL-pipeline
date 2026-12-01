import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src import pipeline


class PipelineTests(unittest.TestCase):
    def run_pipeline(self, status, arguments):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        batch_dir = root / 'output' / 'batches' / 'batch-1'
        batch_dir.mkdir(parents=True)
        (batch_dir / 'extracted.json').write_text(json.dumps({'records': {}}))

        def logged(operation):
            class Run:
                pipeline_run_id = 'batch-1'
            return operation(Run())

        with patch.object(pipeline, 'PROJECT_ROOT', root), \
             patch.object(pipeline, 'export', return_value=0), \
             patch.object(pipeline, 'logged_run', side_effect=logged), \
             patch.object(pipeline, 'transform', return_value={'status': status}), \
             patch.object(pipeline, 'load_main', return_value=0) as loader:
            result = pipeline.main(arguments)
        return result, loader

    def test_success_loads_matching_batch(self):
        result, loader = self.run_pipeline('PASS', [])
        self.assertEqual(result, 0)
        self.assertTrue(loader.called)
        self.assertTrue(loader.call_args.args[0][0].endswith('handover_manifest.json'))

    def test_review_and_extract_only_never_load(self):
        result, loader = self.run_pipeline('REVIEW', [])
        self.assertEqual(result, 1)
        loader.assert_not_called()
        result, loader = self.run_pipeline('PASS', ['--extract-transform-only'])
        self.assertEqual(result, 0)
        loader.assert_not_called()

    def test_demo_files_uses_csv_extraction_not_supabase(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            batch_dir = root / 'output' / 'batches' / 'batch-1'
            batch_dir.mkdir(parents=True)
            (batch_dir / 'extracted.json').write_text(json.dumps({'records': {}}))

            def logged(operation):
                class Run:
                    pipeline_run_id = 'batch-1'
                return operation(Run())

            with patch.object(pipeline, 'PROJECT_ROOT', root), \
                 patch.object(pipeline, 'logged_run', side_effect=logged), \
                 patch.object(pipeline, 'extract', return_value=0) as extract, \
                 patch.object(pipeline, 'export') as export, \
                 patch.object(pipeline, 'transform', return_value={'status': 'PASS'}), \
                 patch.object(pipeline, 'load_main', return_value=0):
                self.assertEqual(pipeline.main(['--demo-files']), 0)
            extract.assert_called_once()
            export.assert_not_called()
            self.assertIn(str(root / 'demo' / 'bookings.csv'), extract.call_args.args[0])

    def test_guided_mode_pauses_for_each_stage(self):
        with patch('builtins.input', return_value='') as prompt:
            result, loader = self.run_pipeline('PASS', ['--guided'])
        self.assertEqual(result, 0)
        self.assertTrue(loader.called)
        self.assertEqual(prompt.call_count, 3)

    def test_guided_extract_only_skips_load_pause(self):
        with patch('builtins.input', return_value='') as prompt:
            result, loader = self.run_pipeline('PASS', ['--guided', '--extract-transform-only'])
        self.assertEqual(result, 0)
        loader.assert_not_called()
        self.assertEqual(prompt.call_count, 2)


if __name__ == '__main__':
    unittest.main()
