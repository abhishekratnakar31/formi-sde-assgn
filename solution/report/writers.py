"""Report file writers matching the exact output contract."""
from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

from solution.report.queries import (
    fetch_batch_summary,
    fetch_daily_overview,
    fetch_data_quality,
    fetch_lead_report,
    fetch_rejections,
    prepare_report_tables,
)


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter=",", lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def generate_reports(conn: sqlite3.Connection, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    prepare_report_tables(conn)

    # 1. batch_summary.csv
    batch_rows = fetch_batch_summary(conn)
    _write_csv(
        out_dir / "batch_summary.csv",
        [
            "workflow_id",
            "batch_id",
            "total_leads",
            "yet_to_reach_out",
            "in_progress_telephony_failed",
            "in_progress_dialed",
            "completed",
        ],
        [
            [
                r["workflow_id"],
                r["batch_id"],
                r["total_leads"],
                r["yet_to_reach_out"],
                r["in_progress_telephony_failed"],
                r["in_progress_dialed"],
                r["completed"],
            ]
            for r in batch_rows
        ],
    )

    # 2. daily_overview.csv
    daily_rows = fetch_daily_overview(conn)
    _write_csv(
        out_dir / "daily_overview.csv",
        ["workflow_id", "date", "total_calls", "connected_calls", "connectivity_rate", "success_leads"],
        [
            [
                r["workflow_id"],
                r["date"],
                r["total_calls"],
                r["connected_calls"],
                f"{(r['connected_calls'] / r['total_calls']):.4f}" if r["total_calls"] else "0.0000",
                r["success_leads"],
            ]
            for r in daily_rows
        ],
    )

    # 3. lead_report.csv
    lead_rows = fetch_lead_report(conn)
    _write_csv(
        out_dir / "lead_report.csv",
        [
            "workflow_id",
            "external_ref",
            "batch_id",
            "phone_masked",
            "bucket",
            "total_calls",
            "connected_calls",
            "last_call_at",
            "current_disposition",
            "ever_success",
        ],
        [
            [
                r["workflow_id"],
                r["external_ref"],
                r["batch_id"],
                r["phone_masked"],
                r["bucket"],
                r["total_calls"],
                r["connected_calls"],
                r["last_call_at"],
                r["current_disposition"],
                "true" if r["ever_success"] else "false",
            ]
            for r in lead_rows
        ],
    )

    # 4. rejections.csv
    rej_rows = fetch_rejections(conn)
    _write_csv(
        out_dir / "rejections.csv",
        ["workflow_id", "batch_id", "row_number", "reason"],
        [[r["workflow_id"], r["batch_id"], r["row_number"], r["reason"]] for r in rej_rows],
    )

    # 5. data_quality.json
    dq = fetch_data_quality(conn)
    (out_dir / "data_quality.json").write_text(
        json.dumps(dq, indent=2) + "\n", encoding="utf-8"
    )

