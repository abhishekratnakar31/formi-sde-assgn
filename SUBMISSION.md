# Submission

## Candidate
- **Name:** Abhishek Ratnakar
- **Assignment chosen:** assignment-a-data
- **Time spent (honest estimate):** 6 hours

## How to run
```bash
# 1. Setup environment
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Generate synthetic data (example)
python3 assignment-a-data/tools/generate_data.py --seed 42 --scale small --out data

# 3. Ingest drops incrementally and generate reports
python3 -m solution.cli ingest data/drop_1
python3 -m solution.cli ingest data/drop_2
python3 -m solution.cli report --out reports/

# 4. Run tests
pytest -v solution/tests
```

## Design
The pipeline is a two-stage, SQLite-backed CLI (`solution/cli.py`) using Python 3.11+ standard library:

1. **Ingestion (`solution/ingest/leads.py`, `solution/ingest/events.py`):**
   - **Leads:** Normalizes headers against schema `name`/`aliases`, skips blank rows without counting them, validates fields in schema order (first failure rejects into `lead_rejections`; optional field failures record `NULL` and increment `field_warnings`), merges duplicates on `(workflow_id, phone_hmac)` with non-null last-write-wins while preserving the first `batch_id`, and applies schema defaults (`preferred_language -> en`) to remaining null fields.
   - **Events:** Validates JSON, `event_id`, and IST timestamp before deduplicating `event_id`, then appends valid events into an append-only `interaction_ledger` table.
   - **Idempotency:** `ingested_files` tracks processed files by content SHA-256 (`file_sha256`); `interaction_ledger.event_id` prevents duplicate event processing across drops.
2. **PII Protection (`solution/pii.py`):**
   - `phone` is normalized to `+91XXXXXXXXXX`, hashed with keyed HMAC-SHA256 (`phone_hmac`) for deterministic linking, and masked as `+91******XXXX` (`phone_masked`) for reporting. `customer_name` is validated for presence and never stored in plaintext.
3. **SQL Reporting (`solution/report/queries.py`, `solution/report/writers.py`):**
   - `prepare_report_tables()` materializes indexed `TEMP TABLE`s (with explicit `INTEGER` affinity on `lead_id`) once per report run, then resolves `phone_hmac` direct links + `disposition.override` `call_id` joins, event classification precedence (`malformed -> duplicate -> orphan -> unknown_disposition`), effective disposition (`ROW_NUMBER()` over `disposition.override` then `disposition.set`), bucket classification, and aggregations in SQLite.

## Decisions & assumptions
| Decision | Why | Alternative considered |
|---|---|---|
| SQLite with WAL mode & batched transactions | Zero external setup, portable, fast bulk `executemany` | PostgreSQL via `docker-compose.yml` |
| Keyed HMAC-SHA256 for `phone_hmac` + `phone_masked`, discarding `customer_name` | Protects PII at rest while preserving deterministic event-to-lead joins | Symmetric encryption (`Fernet`) on all PII columns |
| Report-time SQL linking for `interaction_ledger` | Cleanly resolves out-of-order events (`disposition.override` before `call.initiated`, `drop_1` events before `drop_2` leads) | Eager linking during ingestion with a separate quarantine table to replay |
| `seen_ignored_events` table for unknown dispositions | Ensures re-seeing an unknown-disposition `event_id` counts as `duplicate_events_dropped` rather than double-counting `unknown_disposition_events` | Ignoring without tracking `event_id` |

## Failure modes considered
- **Re-running `ingest` on the same drop (or copied files):** `ingested_files` keys files by content SHA-256, skipping already-processed files while still ingesting regenerated files at the same path.
- **Duplicate `event_id` across drops & duplicate `call.initiated`:** Caught via `seen_event_ids` / `PRIMARY KEY (event_id)`, and `initiated_calls` deduplicates `call.initiated` per `(workflow_id, call_id)`.
- **Encoding & locale quirks:** CSV/JSONL files open with `utf-8-sig` (UTF-8 BOM safe), `DD-Mon-YYYY` dates use a locale-independent month map, and `-0` decimals normalize to `0.00`.
- **Out-of-order events & cross-drop orphans:** `interaction_ledger` stores valid events regardless of whether the lead exists yet; SQL CTEs resolve links and `orphan_events` at report time.
- **Malformed JSONL lines / missing `event_id` / invalid timestamps:** Counted in `malformed_events` and skipped without aborting the file.
- **Not handled:** Concurrent `ingest` writers from multiple processes at the exact same time (single-writer CLI assumption).

## Testing
- **Unit tests (`solution/tests/test_parsers.py`, `solution/tests/test_leads.py`):** Phone normalization (6+ formats and invalid cases), date formats (`YYYY-MM-DD`, `DD/MM/YYYY`, `DD-MM-YYYY`, `DD-Mon-YYYY`, `31/02/2026`, `31-Feb-2026`), decimal currency parsing (including `-0`), header normalization, schema-order rejection vs optional field warnings, duplicate merging, UTF-8 BOM & content-hash idempotency, and PII absence in DB.
- **End-to-end tests (`solution/tests/test_derived_and_e2e.py`):** Effective disposition precedence, bucket logic, retroactive orphan linking across drops, duplicate `call.initiated` deduplication, malformed timestamp not burning `event_id`, `disposition.override`-only `call_id` fallback, `orphan` vs `unknown_disposition` precedence, UTC-to-IST boundary conversion, and idempotent re-ingestion (13 tests total, all passing).

## Results
Verified on `generate_data.py --seed 42 --scale small`:
- `lead_rows_total`: 2057 (`1892` unique leads, `108` rejected, `57` merged duplicates, `122` field warnings)
- `events_total`: 8745 (`8` malformed, `237` duplicates dropped, `462` final orphan events, `18` unknown dispositions)
- Re-ingesting `drop_1` processed `0` files and skipped all `5` files idempotently.

Verified on `generate_data.py --seed 42 --scale large` (143,990 lead rows, 632,602 event lines):
- `ingest drop_1`: `12.03s` | `ingest drop_2`: `22.11s` | `report`: `7.02s` | **Total: `41.16s`** (under the 2-minute stretch goal).
- `lead_rows_total`: 143,990 (`132,903` unique leads, `7,097` rejected, `3,990` merged duplicates, `8,218` field warnings)
- `events_total`: 632,602 (`631` malformed, `18,490` duplicates dropped, `34,424` final orphan events, `1,005` unknown dispositions)

## If I had another day
1. Add PostgreSQL backend support via `psycopg` alongside SQLite.
2. Add a `--verify` / schema-lint command for validating new workflow JSONs before ingestion.
3. Add structured logging and per-drop ingestion metrics.
