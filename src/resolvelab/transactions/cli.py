"""Run the isolated PostgreSQL recovery checks without model credentials."""

import argparse
import os
from pathlib import Path

from ..evaluation import write_report


def main(argv):
    parser = argparse.ArgumentParser(prog="resolvelab commerce", description=__doc__)
    parser.add_argument("command", choices=["check"], help="Use RESOLVELAB_POSTGRES_DSN (sandbox only)")
    parser.add_argument("--workers", type=int, choices=range(2, 9), default=4)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    dsn = os.environ.get("RESOLVELAB_POSTGRES_DSN", "").strip()
    if not dsn:
        parser.error("Set RESOLVELAB_POSTGRES_DSN to a dedicated test database")
    try:
        import psycopg

        from .checks import check
    except ImportError:
        parser.error("Install the postgres extra with pip install 'resolvelab[postgres]'")
    try:
        report = check(dsn, args.workers)
    except psycopg.Error as exc:
        # Connection errors can include user-supplied connection parameters.
        parser.error(f"PostgreSQL check failed ({exc.sqlstate or type(exc).__name__})")
    if args.output:
        write_report(args.output, report)
    for row in report["checks"]:
        print("PASS" if row["passed"] else "FAIL", row["name"], row["observed"])
    return 0 if report["passed"] else 1
