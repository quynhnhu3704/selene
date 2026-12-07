"""Offline curated JSON validation/import; never fetches arbitrary URLs."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.styling_rules import import_dataset, read_dataset

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=['rules', 'trends'])
    parser.add_argument('source')
    parser.add_argument('--output', help='Omit for validation only')
    args = parser.parse_args()
    try:
        count = (import_dataset(args.source, args.output, args.kind) if args.output
                 else len(read_dataset(args.source, args.kind)))
        print(f'OK: {count} {args.kind}; ' + ('saved atomically' if args.output else 'validation only'))
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Import rejected; destination unchanged: {exc}\n')

if __name__ == '__main__':
    main()
