"""Command-line interface for duplicate-file-check."""

import argparse
import json
from . import __version__
from .core import scan


def _nonnegative(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a nonnegative integer") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative integer")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Find duplicate file contents with read-only, streaming SHA-256 scans.")
    parser.add_argument("paths", nargs="+", help="files or directory trees to compare")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--min-size", type=_nonnegative, default=1, metavar="BYTES",
                        help="minimum file size to compare (default: 1; use 0 for empty files)")
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                        help="skip matching basenames or root-relative POSIX paths; repeatable")
    args = parser.parse_args(argv)
    report = scan(args.paths, min_size=args.min_size, excludes=tuple(args.exclude))
    try:
        if args.format == "json":
            print(json.dumps(report, indent=2, ensure_ascii=True))
        else:
            summary = report["summary"]
            print(f"{'Complete' if report['complete'] else 'INCOMPLETE'} scan: "
                  f"{summary['files_scanned']} files, {summary['files_hashed']} hashed")
            print(f"{summary['duplicate_groups']} duplicate groups, "
                  f"{summary['duplicate_files']} files in groups, "
                  f"{summary['redundant_bytes']} redundant bytes")
            for group in report["groups"]:
                print(f"\n{group['size_bytes']} bytes each; SHA-256 {group['sha256']}")
                for path in group["paths"]:
                    # Escape terminal control characters and embedded newlines.
                    print(f"  {ascii(path)}")
            skipped = ", ".join(f"{key.removeprefix('skipped_')}={value}"
                                for key, value in summary.items() if key.startswith("skipped_"))
            print(f"Skipped: {skipped}")
            for error in report["errors"]:
                print(f"Error: {ascii(error['path'])}: {ascii(error['message'])}")
    except BrokenPipeError:
        # Avoid a traceback when a consumer closes the report pipe early.
        return 2
    if not report["complete"]:
        return 2
    return 1 if report["groups"] else 0
