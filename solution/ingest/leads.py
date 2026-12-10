"""Lead CSV ingestion: header matching, validation, rejection, and duplicate merging."""
from __future__ import annotations

import csv
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from solution.config import FieldSpec, WorkflowSchema
from solution.db.connection import file_sha256, increment_counters
from solution.parsers import (
    normalize_header,
    parse_date,
    parse_decimal,
    parse_enum,
    parse_phone,
)
from solution.pii import hash_phone, mask_phone


def _build_column_map(headers: list[str], schema: WorkflowSchema) -> dict[int, FieldSpec]:
    """Map CSV column indices to schema FieldSpecs using normalized name/aliases."""
    lookup: dict[str, FieldSpec] = {}
    for field in schema.fields:
        lookup[normalize_header(field.name)] = field
        for alias in field.aliases:
            lookup[normalize_header(alias)] = field

    col_map: dict[int, FieldSpec] = {}
    for idx, raw_header in enumerate(headers):
        norm = normalize_header(raw_header)
        if norm in lookup:
            col_map[idx] = lookup[norm]
    return col_map


def _parse_field_value(raw: str, field: FieldSpec) -> tuple[str | None, bool]:
    """Parse a trimmed non-empty value for a field. Returns (parsed_value, is_valid)."""
    if field.field_type == "string":
        return raw, True
    if field.field_type == "phone":
        parsed = parse_phone(raw)
        return parsed, parsed is not None
    if field.field_type == "date":
        parsed = parse_date(raw)
        return parsed, parsed is not None
    if field.field_type == "decimal":
        parsed = parse_decimal(raw)
        return parsed, parsed is not None
    if field.field_type == "enum":
        parsed = parse_enum(raw, field.values)
        return parsed, parsed is not None
    return raw, True


def ingest_leads_dir(
    conn: sqlite3.Connection,
    drop_dir: Path,
    schemas: dict[str, WorkflowSchema],
    pii_secret: bytes,
) -> dict[str, int]:
    """Ingest all lead CSVs under <drop_dir>/leads/<workflow_id>/*.csv in deterministic order."""
    leads_root = drop_dir / "leads"
    stats = {"files_processed": 0, "files_skipped": 0, "leads_inserted": 0, "leads_merged": 0, "rejected": 0}
    if not leads_root.exists():
        return stats

    drop_name = drop_dir.name

    for wf_dir in sorted(p for p in leads_root.iterdir() if p.is_dir()):
        workflow_id = wf_dir.name
        if workflow_id not in schemas:
            continue
        schema = schemas[workflow_id]

        # Load existing leads for this workflow once for fast in-memory merge tracking
        existing_leads: dict[str, tuple[str, dict[str, str | None]]] = {}
        for row in conn.execute(
            "SELECT phone_hmac, external_ref, attributes_json FROM leads WHERE workflow_id = ?",
            (workflow_id,),
        ):
            existing_leads[row["phone_hmac"]] = (
                row["external_ref"],
                json.loads(row["attributes_json"]),
            )

        for csv_path in sorted(wf_dir.glob("*.csv")):
            file_key = f"lead:{workflow_id}:{csv_path.name}:{file_sha256(csv_path)}"
            already = conn.execute(
                "SELECT 1 FROM ingested_files WHERE file_key = ?", (file_key,)
            ).fetchone()
            if already:
                stats["files_skipped"] += 1
                continue

            batch_id = csv_path.stem
            inserts: list[tuple[str, str, str, str, str, str]] = []
            updates: list[tuple[str, str, str, str]] = []
            rejections: list[tuple[str, str, int, str]] = []
            row_total = 0
            merged_count = 0
            warnings_count = 0

            with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                try:
                    headers = next(reader)
                except StopIteration:
                    headers = []

                col_map = _build_column_map(headers, schema)
                field_to_idx = {spec.name: idx for idx, spec in col_map.items()}

                row_number = 0
                for raw_row in reader:
                    # Skip completely blank rows without counting them
                    if all(cell.strip() == "" for cell in raw_row):
                        continue

                    row_number += 1
                    row_total += 1

                    # Extract trimmed values per schema field
                    raw_values: dict[str, str] = {}
                    for field in schema.fields:
                        idx = field_to_idx.get(field.name)
                        if idx is not None and idx < len(raw_row):
                            raw_values[field.name] = raw_row[idx].strip()
                        else:
                            raw_values[field.name] = ""

                    # Validate in schema order
                    rejection_reason: str | None = None
                    row_warnings = 0
                    parsed_values: dict[str, str | None] = {}

                    for field in schema.fields:
                        val = raw_values[field.name]
                        if val == "":
                            if field.required:
                                rejection_reason = f"missing_required:{field.name}"
                                break
                            parsed_values[field.name] = None
                            continue

                        parsed, is_valid = _parse_field_value(val, field)
                        if not is_valid:
                            if field.field_type == "phone":
                                rejection_reason = "invalid_phone"
                                break
                            if field.required:
                                rejection_reason = f"invalid_{field.name}"
                                break
                            parsed_values[field.name] = None
                            row_warnings += 1
                        else:
                            parsed_values[field.name] = parsed

                    if rejection_reason is not None:
                        rejections.append((workflow_id, batch_id, row_number, rejection_reason))
                        stats["rejected"] += 1
                        continue

                    warnings_count += row_warnings
                    canonical_phone = parsed_values["phone"]
                    assert canonical_phone is not None
                    p_hmac = hash_phone(canonical_phone, pii_secret)
                    p_masked = mask_phone(canonical_phone)
                    ext_ref = parsed_values[schema.reference_field] or ""

                    attrs = {
                        f.name: parsed_values.get(f.name)
                        for f in schema.fields
                        if not f.pii and not f.reference
                    }

                    defaults = {
                        f.name: f.default
                        for f in schema.fields
                        if not f.pii and not f.reference and f.default is not None
                    }

                    if p_hmac not in existing_leads:
                        for k, d_val in defaults.items():
                            if attrs.get(k) is None:
                                attrs[k] = d_val
                        existing_leads[p_hmac] = (ext_ref, attrs)
                        inserts.append(
                            (workflow_id, p_hmac, p_masked, ext_ref, batch_id, json.dumps(attrs))
                        )
                        stats["leads_inserted"] += 1
                    else:
                        prev_ref, prev_attrs = existing_leads[p_hmac]
                        new_ref = ext_ref if ext_ref else prev_ref
                        merged_attrs = dict(prev_attrs)
                        for k, v in attrs.items():
                            if v is not None:
                                merged_attrs[k] = v
                        for k, d_val in defaults.items():
                            if merged_attrs.get(k) is None:
                                merged_attrs[k] = d_val
                        existing_leads[p_hmac] = (new_ref, merged_attrs)
                        updates.append(
                            (new_ref, json.dumps(merged_attrs), workflow_id, p_hmac)
                        )
                        merged_count += 1
                        stats["leads_merged"] += 1

            now_iso = datetime.now(timezone.utc).isoformat()
            with conn:
                if inserts:
                    conn.executemany(
                        """
                        INSERT INTO leads (workflow_id, phone_hmac, phone_masked, external_ref, batch_id, attributes_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        inserts,
                    )
                if updates:
                    conn.executemany(
                        """
                        UPDATE leads SET external_ref = ?, attributes_json = ?
                        WHERE workflow_id = ? AND phone_hmac = ?
                        """,
                        updates,
                    )
                if rejections:
                    conn.executemany(
                        """
                        INSERT INTO lead_rejections (workflow_id, batch_id, row_number, reason)
                        VALUES (?, ?, ?, ?)
                        """,
                        rejections,
                    )
                increment_counters(
                    conn,
                    {
                        "lead_rows_total": row_total,
                        "duplicate_lead_rows_merged": merged_count,
                        "field_warnings": warnings_count,
                    },
                )
                conn.execute(
                    "INSERT INTO ingested_files (file_key, drop_name, file_type, ingested_at) VALUES (?, ?, 'lead', ?)",
                    (file_key, drop_name, now_iso),
                )
            stats["files_processed"] += 1

    return stats

