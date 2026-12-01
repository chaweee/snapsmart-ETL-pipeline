"""Run the demo ETL pipeline with the same batch ID across all stages."""

import argparse
import csv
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
    parser.add_argument('--guided', action='store_true',
                        help='Pause between ETL stages and show output file locations')
    args = parser.parse_args(argv)
    batch = {}

    if args.guided:
        source = 'local demo CSV files' if args.demo_files else 'demo Supabase source tables'
        print(f'\nSTAGE 1: EXTRACT from {source}')
        input('Press Enter to extract... ')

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
    if args.guided:
        if not args.demo_files:
            print(f"Raw extracted CSVs: {PROJECT_ROOT / 'data' / 'raw'}")
        else:
            print(f"Input CSVs: {PROJECT_ROOT / 'demo'}")
        print(f"Batch snapshot: {batch_dir / 'extracted.json'}")
        print('\nSTAGE 2: CLEAN AND TRANSFORM')
        input('Open the source files if needed, then press Enter to transform... ')
    with (batch_dir / 'extracted.json').open(encoding='utf-8') as file:
        snapshot = json.load(file)
    report = transform(snapshot, batch_dir / 'transformed')
    print(f"Batch {batch['id']}: {report['status']}; results: {batch_dir / 'transformed'}")
    if report['status'] != 'PASS':
        return 1
    if args.guided:
        transformed = batch_dir / 'transformed'
        print(f'Cleaned bookings CSV: {transformed / "cleaned_bookings.csv"}')
        print(f'Cleaned payments CSV: {transformed / "cleaned_payments.csv"}')
        print(f'Target-ready CSVs: {transformed / "transformed_bookings.csv"}')
        print(f'                   {transformed / "transformed_payments.csv"}')
        print(f'Quality report: {transformed / "quality_report.json"}')
        cleaned_file = transformed / 'cleaned_bookings.csv'
        if snapshot['records'].get('bookings') and cleaned_file.is_file():
            with cleaned_file.open(encoding='utf-8', newline='') as file:
                cleaned_first = next(csv.DictReader(file), None)
            if cleaned_first:
                print('Sample client name before:', repr(snapshot['records']['bookings'][0]['client_name']))
                print('Sample client name after: ', repr(cleaned_first['client_name']))
    if args.extract_transform_only:
        return 0
    if args.guided:
        print('\nSTAGE 3: LOAD into analytics tables in the configured demo database')
        input('Open the cleaned files if needed, then press Enter to load... ')
    return load_main([str(batch_dir / 'transformed' / 'handover_manifest.json')])


if __name__ == '__main__':
    raise SystemExit(main())
