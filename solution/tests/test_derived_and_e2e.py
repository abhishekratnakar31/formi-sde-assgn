"""End-to-end tests: effective disposition, buckets, orphan resolution, and idempotency."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from solution.config import load_dispositions, load_schemas
from solution.db.connection import get_connection, init_db
from solution.ingest.events import ingest_events_dir
from solution.ingest.leads import ingest_leads_dir
from solution.report.writers import generate_reports


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_effective_disposition_buckets_and_retroactive_orphans(tmp_path: Path):
    schemas = load_schemas()
    dispositions = load_dispositions()
    conn = get_connection(tmp_path / "e2e.db")
    init_db(conn, dispositions)
    secret = b"test-secret"

    # Drop 1: 3 leads (L1, L2, L3) + events for L1, L2, and L4 (L4 not uploaded yet!)
    d1_leads = tmp_path / "drop_1" / "leads" / "motor_renewal"
    d1_leads.mkdir(parents=True)
    (d1_leads / "batch_001.csv").write_text(
        "\n".join([
            "customer_name,phone,policy_number",
            "L1,9876543210,MOT/001",
            "L2,9876543211,MOT/002",
            "L3,9876543212,MOT/003",
        ]) + "\n",
        encoding="utf-8",
    )

    d1_events = tmp_path / "drop_1" / "events"
    d1_events.mkdir(parents=True)
    events_d1 = [
        # L1: call_1 telephony_failed -> bucket in_progress_telephony_failed
        {"event_id": "e1", "event_type": "call.initiated", "workflow_id": "motor_renewal",
         "call_id": "c1", "occurred_at": "2026-10-05T10:00:00+05:30", "phone": "9876543210", "payload": {}},
        {"event_id": "e2", "event_type": "call.telephony_failed", "workflow_id": "motor_renewal",
         "call_id": "c1", "occurred_at": "2026-10-05T10:00:05+05:30", "phone": "9876543210", "payload": {"reason": "sip_503"}},
        # L2: call_2 connected + disposition.set(callback_requested), overridden to renewed (terminal+success)
        {"event_id": "e3", "event_type": "call.initiated", "workflow_id": "motor_renewal",
         "call_id": "c2", "occurred_at": "2026-10-05T11:00:00+05:30", "phone": "9876543211", "payload": {}},
        {"event_id": "e4", "event_type": "call.connected", "workflow_id": "motor_renewal",
         "call_id": "c2", "occurred_at": "2026-10-05T11:00:10+05:30", "phone": "9876543211", "payload": {}},
        {"event_id": "e5", "event_type": "disposition.set", "workflow_id": "motor_renewal",
         "call_id": "c2", "occurred_at": "2026-10-05T11:02:00+05:30", "phone": "9876543211",
         "payload": {"disposition_code": "callback_requested"}},
        {"event_id": "e6", "event_type": "disposition.override", "workflow_id": "motor_renewal",
         "call_id": "c2", "occurred_at": "2026-10-05T12:00:00+05:30",
         "payload": {"disposition_code": "renewed", "overridden_by": "sup1", "reason": "qa"}},
        # L4 (orphan in drop_1): call_4 initiated + connected
        {"event_id": "e7", "event_type": "call.initiated", "workflow_id": "motor_renewal",
         "call_id": "c4", "occurred_at": "2026-10-05T18:40:00Z", "phone": "+919876543213", "payload": {}},
        # Pure orphan (never uploaded)
        {"event_id": "e8", "event_type": "call.initiated", "workflow_id": "motor_renewal",
         "call_id": "c99", "occurred_at": "2026-10-05T13:00:00+05:30", "phone": "9999999999", "payload": {}},
        # Malformed & unknown disposition
        "{bad json",
        {"event_id": "e9", "event_type": "disposition.set", "workflow_id": "motor_renewal",
         "call_id": "c2", "occurred_at": "2026-10-05T11:03:00+05:30", "phone": "9876543211",
         "payload": {"disposition_code": "bogus_code"}},
    ]
    (d1_events / "events_0001.jsonl").write_text(
        "\n".join(x if isinstance(x, str) else json.dumps(x) for x in events_d1) + "\n",
        encoding="utf-8",
    )

    ingest_leads_dir(conn, tmp_path / "drop_1", schemas, secret)
    ingest_events_dir(conn, tmp_path / "drop_1", dispositions, secret)
    # Re-ingest drop_1 -> must be idempotent
    ingest_leads_dir(conn, tmp_path / "drop_1", schemas, secret)
    ingest_events_dir(conn, tmp_path / "drop_1", dispositions, secret)

    rep1 = tmp_path / "rep1"
    generate_reports(conn, rep1)
    dq1 = json.loads((rep1 / "data_quality.json").read_text(encoding="utf-8"))
    assert dq1["orphan_events"] == 2  # e7 (L4) + e8 (pure orphan)
    assert dq1["malformed_events"] == 1
    assert dq1["unknown_disposition_events"] == 1

    # Drop 2: L4 arrives! e7 must now link retroactively and orphan_events drops to 1
    d2_leads = tmp_path / "drop_2" / "leads" / "motor_renewal"
    d2_leads.mkdir(parents=True)
    (d2_leads / "batch_002.csv").write_text(
        "customer_name,phone,policy_number\nL4,9876543213,MOT/004\n",
        encoding="utf-8",
    )
    ingest_leads_dir(conn, tmp_path / "drop_2", schemas, secret)
    ingest_events_dir(conn, tmp_path / "drop_2", dispositions, secret)

    rep2 = tmp_path / "rep2"
    generate_reports(conn, rep2)
    dq2 = json.loads((rep2 / "data_quality.json").read_text(encoding="utf-8"))
    assert dq2["orphan_events"] == 1  # only e8 remains orphan

    lead_rows = _read_csv(rep2 / "lead_report.csv")
    by_ref = {r["external_ref"]: r for r in lead_rows}
    assert by_ref["MOT/001"]["bucket"] == "in_progress_telephony_failed"
    assert by_ref["MOT/002"]["bucket"] == "completed"
    assert by_ref["MOT/002"]["current_disposition"] == "renewed"
    assert by_ref["MOT/002"]["ever_success"] == "true"
    assert by_ref["MOT/003"]["bucket"] == "yet_to_reach_out"
    assert by_ref["MOT/004"]["bucket"] == "in_progress_dialed"
    # 18:40:00Z == 2026-10-06T00:10:00+05:30 in IST!
    assert by_ref["MOT/004"]["last_call_at"] == "2026-10-06T00:10:00+05:30"

    daily_rows = _read_csv(rep2 / "daily_overview.csv")
    assert [(r["date"], r["total_calls"], r["connected_calls"], r["success_leads"]) for r in daily_rows] == [
        ("2026-10-05", "2", "1", "1"),
        ("2026-10-06", "1", "0", "0"),
    ]

    conn.close()


def test_duplicate_call_initiated_different_event_ids(tmp_path: Path):
    schemas = load_schemas()
    dispositions = load_dispositions()
    conn = get_connection(tmp_path / "dup_call.db")
    init_db(conn, dispositions)
    secret = b"test-secret"

    wf = tmp_path / "drop_1" / "leads" / "motor_renewal"
    wf.mkdir(parents=True)
    (wf / "batch_001.csv").write_text(
        "customer_name,phone,policy_number\nEve,9876543222,MOT/100\n",
        encoding="utf-8",
    )
    ev_dir = tmp_path / "drop_1" / "events"
    ev_dir.mkdir(parents=True)
    (ev_dir / "events_0001.jsonl").write_text(
        "\n".join([
            json.dumps({"event_id": "ei_1", "event_type": "call.initiated", "workflow_id": "motor_renewal",
                        "call_id": "call_dup", "occurred_at": "2026-10-05T10:00:00+05:30", "phone": "9876543222", "payload": {}}),
            json.dumps({"event_id": "ei_2", "event_type": "call.initiated", "workflow_id": "motor_renewal",
                        "call_id": "call_dup", "occurred_at": "2026-10-05T10:00:01+05:30", "phone": "9876543222", "payload": {}}),
        ]) + "\n",
        encoding="utf-8",
    )
    ingest_leads_dir(conn, tmp_path / "drop_1", schemas, secret)
    ingest_events_dir(conn, tmp_path / "drop_1", dispositions, secret)
    rep = tmp_path / "rep"
    generate_reports(conn, rep)
    rows = _read_csv(rep / "lead_report.csv")
    assert len(rows) == 1
    assert rows[0]["total_calls"] == "1"
    conn.close()


def test_malformed_timestamp_does_not_burn_event_id(tmp_path: Path):
    schemas = load_schemas()
    dispositions = load_dispositions()
    conn = get_connection(tmp_path / "malformed_id.db")
    init_db(conn, dispositions)
    secret = b"test-secret"

    wf = tmp_path / "drop_1" / "leads" / "motor_renewal"
    wf.mkdir(parents=True)
    (wf / "batch_001.csv").write_text(
        "customer_name,phone,policy_number\nAna,9876543230,MOT/200\n",
        encoding="utf-8",
    )
    ev_dir = tmp_path / "drop_1" / "events"
    ev_dir.mkdir(parents=True)
    (ev_dir / "events_0001.jsonl").write_text(
        "\n".join([
            # Malformed occurred_at, same event_id as next valid event
            json.dumps({"event_id": "evt_reuse", "event_type": "call.initiated", "workflow_id": "motor_renewal",
                        "call_id": "c_ana", "occurred_at": "not-a-timestamp", "phone": "9876543230", "payload": {}}),
            json.dumps({"event_id": "evt_reuse", "event_type": "call.initiated", "workflow_id": "motor_renewal",
                        "call_id": "c_ana", "occurred_at": "2026-10-05T10:00:00+05:30", "phone": "9876543230", "payload": {}}),
        ]) + "\n",
        encoding="utf-8",
    )
    ingest_leads_dir(conn, tmp_path / "drop_1", schemas, secret)
    ingest_events_dir(conn, tmp_path / "drop_1", dispositions, secret)
    rep = tmp_path / "rep"
    generate_reports(conn, rep)
    dq = json.loads((rep / "data_quality.json").read_text(encoding="utf-8"))
    rows = _read_csv(rep / "lead_report.csv")
    assert dq["malformed_events"] == 1
    assert dq["duplicate_events_dropped"] == 0
    assert rows[0]["total_calls"] == "1"
    conn.close()


def test_non_override_invalid_phone_is_orphan_and_precedence(tmp_path: Path):
    schemas = load_schemas()
    dispositions = load_dispositions()
    conn = get_connection(tmp_path / "orphan_prec.db")
    init_db(conn, dispositions)
    secret = b"test-secret"

    wf1 = tmp_path / "drop_1" / "leads" / "motor_renewal"
    wf1.mkdir(parents=True)
    (wf1 / "batch_001.csv").write_text(
        "customer_name,phone,policy_number\nBob,9876543231,MOT/201\n",
        encoding="utf-8",
    )
    ev1 = tmp_path / "drop_1" / "events"
    ev1.mkdir(parents=True)
    (ev1 / "events_0001.jsonl").write_text(
        "\n".join([
            # Valid call.initiated for Bob
            json.dumps({"event_id": "e1", "event_type": "call.initiated", "workflow_id": "motor_renewal",
                        "call_id": "c_bob_1", "occurred_at": "2026-10-05T10:00:00+05:30", "phone": "9876543231", "payload": {}}),
            # call.connected with invalid phone on same call_id -> MUST NOT link via call_id; must be orphan!
            json.dumps({"event_id": "e2", "event_type": "call.connected", "workflow_id": "motor_renewal",
                        "call_id": "c_bob_1", "occurred_at": "2026-10-05T10:00:10+05:30", "phone": "bad_phone", "payload": {}}),
            # disposition.set on Bob's call 1
            json.dumps({"event_id": "e3", "event_type": "disposition.set", "workflow_id": "motor_renewal",
                        "call_id": "c_bob_1", "occurred_at": "2026-10-05T10:01:00+05:30", "phone": "9876543231",
                        "payload": {"disposition_code": "callback_requested"}}),
            # Bob's call 2 has NO disposition -> current_disposition must remain callback_requested
            json.dumps({"event_id": "e4", "event_type": "call.initiated", "workflow_id": "motor_renewal",
                        "call_id": "c_bob_2", "occurred_at": "2026-10-05T12:00:00+05:30", "phone": "9876543231", "payload": {}}),
            # Orphan event with unknown disposition -> must count as orphan_events first, NOT unknown_disposition_events
            json.dumps({"event_id": "e5", "event_type": "disposition.set", "workflow_id": "motor_renewal",
                        "call_id": "c_zoe", "occurred_at": "2026-10-05T13:00:00+05:30", "phone": "9876543232",
                        "payload": {"disposition_code": "bogus"}}),
        ]) + "\n",
        encoding="utf-8",
    )

    ingest_leads_dir(conn, tmp_path / "drop_1", schemas, secret)
    ingest_events_dir(conn, tmp_path / "drop_1", dispositions, secret)
    rep1 = tmp_path / "rep1"
    generate_reports(conn, rep1)
    dq1 = json.loads((rep1 / "data_quality.json").read_text(encoding="utf-8"))
    rows1 = _read_csv(rep1 / "lead_report.csv")
    assert dq1["orphan_events"] == 2  # e2 + e5
    assert dq1["unknown_disposition_events"] == 0  # e5 is orphan first!
    assert rows1[0]["total_calls"] == "2"
    assert rows1[0]["connected_calls"] == "0"  # e2 did not link via call_id
    assert rows1[0]["current_disposition"] == "callback_requested"

    # Now Zoe arrives in drop_2 -> e5 is no longer orphan, so it flips to unknown_disposition_events!
    wf2 = tmp_path / "drop_2" / "leads" / "motor_renewal"
    wf2.mkdir(parents=True)
    (wf2 / "batch_002.csv").write_text(
        "customer_name,phone,policy_number\nZoe,9876543232,MOT/202\n",
        encoding="utf-8",
    )
    ingest_leads_dir(conn, tmp_path / "drop_2", schemas, secret)
    rep2 = tmp_path / "rep2"
    generate_reports(conn, rep2)
    dq2 = json.loads((rep2 / "data_quality.json").read_text(encoding="utf-8"))
    assert dq2["orphan_events"] == 1  # only e2
    assert dq2["unknown_disposition_events"] == 1  # e5 now linked, so counted as unknown disposition
    conn.close()

