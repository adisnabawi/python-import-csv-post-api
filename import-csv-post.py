#!/usr/bin/env python3
"""Read rows from CSV files and POST each one to an API endpoint.

Examples:
    # Send every .csv in the data/ folder; URL and token come from the environment
    export API_URL=https://example.com/api/readings
    export API_TOKEN=secret
    python3 import-csv-post.py

    # A single file, or a different folder (add --recursive for subfolders)
    python3 import-csv-post.py data/energy-readings.csv
    python3 import-csv-post.py exports/ --recursive

    # Force a preset, or map columns yourself; JSON body; preview only
    python3 import-csv-post.py data/ --preset education --dry-run
    python3 import-csv-post.py other.csv --url https://example.com/api \\
        --map power="Real Power (kW)" --map energy="Energy (kWh)" \\
        --json --dry-run

For a web interface with live progress, run webapp.py instead.
"""

import argparse
import os
import sys
from pathlib import Path

from csvpost import PRESETS, Settings, Source, find_csv_files, parse_mapping, run_import


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Import CSV files and POST each row to an API.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("paths", nargs="*", default=["data"], metavar="PATH",
                   help="CSV file(s) or folder(s) of CSV files (default: data)")
    p.add_argument("--recursive", action="store_true",
                   help="Also look for CSV files in subfolders")
    p.add_argument("--url", default=os.environ.get("API_URL"),
                   help="API endpoint (default: $API_URL)")
    p.add_argument("--token", default=os.environ.get("API_TOKEN"),
                   help="Access token (default: $API_TOKEN)")
    p.add_argument("--token-field", default="access_key",
                   help="Payload field that carries the token (default: access_key)")
    p.add_argument("--preset", choices=sorted(PRESETS),
                   help="Use this built-in mapping for every file "
                        "(default: pick one per file from its columns)")
    p.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN",
                   help="Map an API field to a CSV column; repeatable. "
                        "Overrides --preset and auto-detection.")
    p.add_argument("--delimiter", default=",", help="CSV delimiter (default: ,)")
    p.add_argument("--encoding", default="utf-8-sig",
                   help="File encoding (default: utf-8-sig, handles a BOM)")
    p.add_argument("--json", action="store_true",
                   help="Send a JSON body instead of form data")
    p.add_argument("--timeout", type=float, default=10.0,
                   help="Request timeout in seconds (default: 10)")
    p.add_argument("--retries", type=int, default=2,
                   help="Retries per row on network/5xx errors (default: 2)")
    p.add_argument("--delay", type=float, default=0.0,
                   help="Seconds to wait between requests (default: 0)")
    p.add_argument("--limit", type=int,
                   help="Only send the first N rows in total, across all files")
    p.add_argument("--dry-run", action="store_true",
                   help="Print payloads without sending them")
    args = p.parse_args(argv)
    args.mapping_label = "custom"

    if args.map:
        try:
            args.mapping = parse_mapping(args.map)
        except ValueError as e:
            p.error(str(e))
    elif args.preset:
        args.mapping = dict(PRESETS[args.preset])
        args.mapping_label = args.preset
    else:
        args.mapping = None
    if not args.dry_run and not args.url:
        p.error("an API URL is required: pass --url or set API_URL")
    return args


def main(argv=None):
    args = parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)  # keep stdout/stderr in order

    try:
        files = find_csv_files(args.paths, args.recursive,
                               warn=lambda m: print(f"warning: {m}", file=sys.stderr))
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not files:
        print("error: no CSV files to process", file=sys.stderr)
        return 2

    settings = Settings(
        url=args.url, token=args.token, token_field=args.token_field,
        mapping=args.mapping, mapping_label=args.mapping_label,
        delimiter=args.delimiter, encoding=args.encoding,
        as_json=args.json, timeout=args.timeout, retries=args.retries,
        delay=args.delay, limit=args.limit, dry_run=args.dry_run,
    )
    sources = [Source(path, str(path)) for path in files]
    sent = failed = skipped = 0

    for ev in run_import(sources, settings):
        if ev.kind == "file":
            print(f"== {ev.source} ({ev.message})")
        elif ev.kind == "file_error":
            skipped += 1
            print(f"error: {ev.source}: {ev.message}", file=sys.stderr)
        else:
            where = f"{Path(ev.source).name}:{ev.line}"
            if args.dry_run:
                sent += 1
                print(f"[dry-run] {where} {ev.message}")
            elif ev.ok:
                sent += 1
                print(f"{where} {ev.message}")
            else:
                failed += 1
                print(f"{where} {ev.message}", file=sys.stderr)

    print(f"Done: {len(files)} file(s), {sent} sent, {failed} failed"
          + (f", {skipped} file(s) skipped." if skipped else "."))
    if skipped:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
