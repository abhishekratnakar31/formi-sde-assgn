"""Unit tests for lead ingestion: validation, rejections, warnings, merging, and PII."""
from __future__ import annotations

import json
from pathlib import Path

from solution.config import load_dispositions, load_schemas
from solution.db.connection import get_connection, init_db
from solution.ingest.leads import ingest_leads_dir
from solution.pii import mask_phone


def test_lead_rejection_warnings_and_merge(tmp_path: Path):
    schemas = load_schemas()
    dispositions = load_dispositions()
    db_path = tmp_path / "test.db"
    conn = get_connection(db_path)
    init_db(conn, dispositions)
    secret = b"test-secret"

    # Drop 1: batch_001.csv
    wf_dir = tmp_path / "drop_1" / "leads" / "motor_renewal"
    wf_dir.mkdir(parents=True)
    (wf_dir / "batch_001.csv").write_text(
        "\n".join([
            "Insured Name,Mobile No,Policy No,Expiry Date,Premium,Language,extra_col",
            "Alice,9876543210,MOT/1,2026-12-01,₹10000,hi,ignored",
            "  ,  , , , , , ",  # blank row -> skipped, not counted in row_number
            ",9876543211,MOT/2,31/02/2026,100,en,x",  # row 2: missing customer_name (warning on date NOT counted)
            "Bob,12345,MOT/3,2026-12-01,100,en,x",    # row 3: invalid_phone
            "Cara,9876543212,MOT/4,31/02/2026,N/A,invalid_lang,x",  # row 4: 3 field warnings
        ]) + "\n",
        encoding="utf-8",
    )

    # Drop 2: batch_002.csv merges Alice (overwrites premium, keeps language=hi since null)
    wf_dir2 = tmp_path / "drop_2" / "leads" / "motor_renewal"
    wf_dir2.mkdir(parents=True)
    (wf_dir2 / "batch_002.csv").write_text(
        "\n".join([
            "customer_name,phone,policy_number,premium_amount,preferred_language",
            "Alice,+91 98765 43210,MOT/1,12000,",
        ]) + "\n",
        encoding="utf-8",
    )

    ingest_leads_dir(conn, tmp_path / "drop_1", schemas, secret)
    ingest_leads_dir(conn, tmp_path / "drop_2", schemas, secret)

    # Check rejections (blank row was skipped, so row numbers are 2 and 3)
    rejs = conn.execute(
        "SELECT row_number, reason FROM lead_rejections ORDER BY row_number"
    ).fetchall()
    assert [(r["row_number"], r["reason"]) for r in rejs] == [
        (2, "missing_required:customer_name"),
        (3, "invalid_phone"),
    ]

    # Check counters
    counters = {
        r["key"]: r["value"]
        for r in conn.execute("SELECT key, value FROM pipeline_counters")
    }
    assert counters["lead_rows_total"] == 5
    assert counters["duplicate_lead_rows_merged"] == 1
    assert counters["field_warnings"] == 3  # only from Cara, not from rejected row 2

    # Check Alice's merged lead: batch_id stays batch_001, no plaintext PII
    leads = conn.execute("SELECT * FROM leads ORDER BY external_ref").fetchall()
    assert len(leads) == 2
    alice = leads[0]
    assert alice["external_ref"] == "MOT/1"
    assert alice["batch_id"] == "batch_001"
    assert alice["phone_masked"] == mask_phone("+919876543210")
    attrs = json.loads(alice["attributes_json"])
    assert attrs["premium_amount"] == "12000.00"
    assert attrs["preferred_language"] == "hi"
    assert "Alice" not in json.dumps(dict(alice))
    assert "9876543210" not in json.dumps(dict(alice))

    # Cara had invalid_lang -> stored null -> default 'en' applied
    cara = leads[1]
    assert json.loads(cara["attributes_json"])["preferred_language"] == "en"

    conn.close()


def test_utf8_bom_and_content_hash_idempotency(tmp_path: Path):
    schemas = load_schemas()
    dispositions = load_dispositions()
    conn = get_connection(tmp_path / "bom.db")
    init_db(conn, dispositions)
    secret = b"test-secret"

    csv_content = "customer_name,phone,policy_number\nDan,9876543219,MOT/9\n"
    wf1 = tmp_path / "drop_1" / "leads" / "motor_renewal"
    wf1.mkdir(parents=True)
    (wf1 / "batch_001.csv").write_text("\ufeff" + csv_content, encoding="utf-8")

    # Identical file copied to another drop path should be skipped via content hash
    wf2 = tmp_path / "drop_copy" / "leads" / "motor_renewal"
    wf2.mkdir(parents=True)
    (wf2 / "batch_001.csv").write_text("\ufeff" + csv_content, encoding="utf-8")

    s1 = ingest_leads_dir(conn, tmp_path / "drop_1", schemas, secret)
    s2 = ingest_leads_dir(conn, tmp_path / "drop_copy", schemas, secret)
    assert s1["leads_inserted"] == 1
    assert s2["files_skipped"] == 1
    assert s2["files_processed"] == 0
    conn.close()

