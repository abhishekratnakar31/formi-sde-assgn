"""CLI entrypoint for Assignment A pipeline."""
from __future__ import annotations

import argparse
from pathlib import Path

from solution.config import (
    default_db_path,
    default_schemas_dir,
    get_pii_secret,
    load_dispositions,
    load_schemas,
)
from solution.db.connection import get_connection, init_db
from solution.ingest.events import ingest_events_dir
from solution.ingest.leads import ingest_leads_dir
from solution.report.writers import generate_reports


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m solution.cli",
        description="Interaction Ledger & Reporting Pipeline (Assignment A)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Path to SQLite database file (default: AU_DB_PATH or ./solution_ledger.db)",
    )
    parser.add_argument(
        "--schemas",
        type=Path,
        default=None,
        help="Path to schemas directory (default: assignment-a-data/schemas)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ingest_p = sub.add_parser("ingest", help="Ingest a drop directory (leads + events)")
    ingest_p.add_argument("drop_dir", type=Path, help="Path to drop directory (e.g. data/drop_1)")

    report_p = sub.add_parser("report", help="Generate the 5 report files")
    report_p.add_argument("--out", type=Path, required=True, help="Output directory for reports")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    db_path = args.db or default_db_path()
    schemas_dir = args.schemas or default_schemas_dir()
    schemas = load_schemas(schemas_dir)
    dispositions = load_dispositions(schemas_dir)
    pii_secret = get_pii_secret()

    conn = get_connection(db_path)
    try:
        init_db(conn, dispositions)
        if args.command == "ingest":
            lead_stats = ingest_leads_dir(conn, args.drop_dir, schemas, pii_secret)
            event_stats = ingest_events_dir(conn, args.drop_dir, dispositions, pii_secret)
            print(f"Ingested {args.drop_dir}: leads={lead_stats}, events={event_stats}")
        elif args.command == "report":
            generate_reports(conn, args.out)
            print(f"Wrote reports to {args.out}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

