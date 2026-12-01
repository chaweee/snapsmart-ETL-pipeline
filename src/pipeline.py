"""Run the demo ETL pipeline with the same batch ID across all stages."""

import argparse
import json

if __package__:
    from .extract import extract
    from .export_supabase import PROJECT_ROOT, export
    from .load import main as load_main
    from .run_log import logged_run
    from .transform import transform
else:
    from extract import extract
    from export_supabase import PROJECT_ROOT, export
    from load import main as load_main
    from run_log import logged_run
    from transform import transform


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extract-transform-only', action='store_true',
                        help='Do not connect to or write to the target database')
    parser.add_argument('--demo-files', action='store_true',
                        help='Extract the fictional CSV files in demo/ instead of Supabase source')
    args = parser.parse_args(argv)
    batch = {}

    def extraction(run):
        batch['id'] = run.pipeline_run_id
        if args.demo_files:
            return extract(['--bookings', str(PROJECT_ROOT / 'demo' / 'bookings.csv'),
                            '--payments', str(PROJECT_ROOT / 'demo' / 'payments.csv'),
                            '--output', str(PROJECT_ROOT / 'output' / 'extracted.json')], run)
        return export([], run)

    result = logged_run(extraction)
    if result:
        return result
    batch_dir = PROJECT_ROOT / 'output' / 'batches' / batch['id']
    with (batch_dir / 'extracted.json').open(encoding='utf-8') as file:
        snapshot = json.load(file)
    report = transform(snapshot, batch_dir / 'transformed')
    print(f"Batch {batch['id']}: {report['status']}; results: {batch_dir / 'transformed'}")
    if report['status'] != 'PASS':
        return 1
    if args.extract_transform_only:
        return 0
    return load_main([str(batch_dir / 'transformed' / 'handover_manifest.json')])


if __name__ == '__main__':
    raise SystemExit(main())
