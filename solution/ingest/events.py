"""Event JSONL ingestion: dedupe, disposition validation, and append-only ledger."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from solution.config import DispositionSpec
from solution.db.connection import file_sha256, increment_counters
from solution.parsers import parse_phone, parse_timestamp_ist
from solution.pii import hash_phone


def ingest_events_dir(
    conn: sqlite3.Connection,
    drop_dir: Path,
    dispositions: dict[tuple[str, str], DispositionSpec],
    pii_secret: bytes,
) -> dict[str, int]:
    """Ingest all event JSONL files under <drop_dir>/events/*.jsonl in filename order."""
    events_root = drop_dir / "events"
    stats = {"files_processed": 0, "files_skipped": 0, "events_appended": 0, "duplicates": 0, "malformed": 0}
    if not events_root.exists():
        return stats

    drop_name = drop_dir.name

    # Load all previously seen event_ids for O(1) dedupe across drops
    seen_event_ids: set[str] = {
        row[0] for row in conn.execute("SELECT event_id FROM interaction_ledger")
    }
    seen_event_ids.update(
        row[0] for row in conn.execute("SELECT event_id FROM seen_ignored_events")
    )

    for jsonl_path in sorted(events_root.glob("*.jsonl")):
        file_key = f"event:{jsonl_path.name}:{file_sha256(jsonl_path)}"
        already = conn.execute(
            "SELECT 1 FROM ingested_files WHERE file_key = ?", (file_key,)
        ).fetchone()
        if already:
            stats["files_skipped"] += 1
            continue

        ledger_rows: list[tuple[str, str, str, str, str | None, str, str, str | None, str]] = []
        ignored_rows: list[tuple[str]] = []
        events_total = 0
        malformed_count = 0
        dup_count = 0
        unknown_disp_count = 0

        with jsonl_path.open("r", encoding="utf-8-sig") as f:
            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue
                events_total += 1

                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError:
                    malformed_count += 1
                    stats["malformed"] += 1
                    continue

                if not isinstance(obj, dict) or not obj.get("event_id"):
                    malformed_count += 1
                    stats["malformed"] += 1
                    continue

                event_id = str(obj["event_id"])
                if event_id in seen_event_ids:
                    dup_count += 1
                    stats["duplicates"] += 1
                    continue

                seen_event_ids.add(event_id)

                event_type = str(obj.get("event_type", ""))
                workflow_id = str(obj.get("workflow_id", ""))
                call_id = str(obj.get("call_id", ""))
                payload = obj.get("payload")
                if not isinstance(payload, dict):
                    payload = {}

                disp_code: str | None = None
                if event_type in ("disposition.set", "disposition.override"):
                    raw_code = payload.get("disposition_code")
                    disp_code = str(raw_code).strip() if raw_code is not None else ""
                    if (workflow_id, disp_code) not in dispositions:
                        unknown_disp_count += 1
                        ignored_rows.append((event_id,))
                        continue

                dt_ist = parse_timestamp_ist(str(obj.get("occurred_at", "")))
                if dt_ist is None:
                    malformed_count += 1
                    stats["malformed"] += 1
                    continue

                raw_phone = obj.get("phone")
                phone_hmac: str | None = None
                if raw_phone is not None and str(raw_phone).strip() != "":
                    canonical = parse_phone(str(raw_phone))
                    if canonical is not None:
                        phone_hmac = hash_phone(canonical, pii_secret)

                ledger_rows.append(
                    (
                        event_id,
                        event_type,
                        workflow_id,
                        call_id,
                        phone_hmac,
                        dt_ist.isoformat(),
                        dt_ist.strftime("%Y-%m-%d"),
                        disp_code,
                        json.dumps(payload),
                    )
                )
                stats["events_appended"] += 1

        now_iso = datetime.now(timezone.utc).isoformat()
        with conn:
            if ledger_rows:
                conn.executemany(
                    """
                    INSERT INTO interaction_ledger (
                        event_id, event_type, workflow_id, call_id,
                        phone_hmac, occurred_at_ist, occurred_date_ist,
                        disposition_code, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    ledger_rows,
                )
            if ignored_rows:
                conn.executemany(
                    "INSERT INTO seen_ignored_events (event_id) VALUES (?)",
                    ignored_rows,
                )
            increment_counters(
                conn,
                {
                    "events_total": events_total,
                    "malformed_events": malformed_count,
                    "duplicate_events_dropped": dup_count,
                    "unknown_disposition_events": unknown_disp_count,
                },
            )
            conn.execute(
                "INSERT INTO ingested_files (file_key, drop_name, file_type, ingested_at) VALUES (?, ?, 'event', ?)",
                (file_key, drop_name, now_iso),
            )
        stats["files_processed"] += 1

    return stats

