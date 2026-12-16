# Assignment A Solution: Interaction Ledger & Reporting Pipeline

A SQLite-backed CLI pipeline (`solution/cli.py`) for ingesting messy lead CSVs and JSONL call events, protecting PII at rest, and producing the five required reports. Supports UTF-8 BOM inputs, locale-independent date parsing, content-hash file idempotency, and SQL-based retroactive orphan linking.

## Structure
- `cli.py`: CLI entrypoint (`ingest` and `report` subcommands)
- `config.py`: Loads workflow schemas and `dispositions.csv`
- `pii.py`: Keyed HMAC-SHA256 hashing (`phone_hmac`) and phone masking (`+91******XXXX`)
- `parsers.py`: Header normalization and phone, date, decimal, enum, and IST timestamp parsers
- `db/`: SQLite schema (`schema.sql`) and WAL-mode connection/counter helpers (`connection.py`)
- `ingest/`: Lead CSV validation/merging (`leads.py`) and event JSONL deduplication/ledger append (`events.py`)
- `report/`: SQL CTE linking & aggregations (`queries.py`) and CSV/JSON output writers (`writers.py`)
- `tests/`: Unit and end-to-end tests (`test_parsers.py`, `test_leads.py`, `test_derived_and_e2e.py`)

## Usage

1. Generate synthetic data (`drop_1` and `drop_2`) using seed `42`:
```bash
python3 assignment-a-data/tools/generate_data.py --seed 42 --scale small --out data
```

2. Ingest the first drop (`drop_1`) into the SQLite ledger:
```bash
python3 -m solution.cli ingest data/drop_1
```

3. Ingest the second drop (`drop_2`) incrementally (merges duplicates and resolves earlier orphans):
```bash
python3 -m solution.cli ingest data/drop_2
```

4. Generate the five report files (`batch_summary.csv`, `daily_overview.csv`, `lead_report.csv`, `rejections.csv`, `data_quality.json`) into `reports/`:
```bash
python3 -m solution.cli report --out reports/
```

5. Run the unit and end-to-end test suite:
```bash
pytest -v solution/tests
```

6. Erase all generated data, reports, and the local SQLite database files:
```bash
rm -rf data reports solution_ledger.db solution_ledger.db-wal solution_ledger.db-shm
```

## Performance (`--scale large`)
Tested on `--seed 42 --scale large` (143,990 lead rows, 632,602 event lines):
- `ingest drop_1`: `12.03s`
- `ingest drop_2`: `22.11s`
- `report`: `7.02s` (using indexed `TEMP TABLE`s in `queries.py`)
- **Total:** `41.16s` (well under the 2-minute stretch target)

Optional flags/env vars:
- `--db <path>` or `AU_DB_PATH`: custom SQLite DB path (default: `./solution_ledger.db`)
- `AU_PII_SECRET`: HMAC key for `phone_hmac`
