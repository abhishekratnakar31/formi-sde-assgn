# AI Usage Disclosure

## Tools used
Antigravity AI assistant, Gemini, ChatGPT

## What I used them for
- Reviewed both assignment specs and mapped out the end-to-end architecture and SQLite schema before writing code.
- Scaffolded the `solution/` modules (`parsers.py`, `ingest/`, `report/`) and wrote the initial `pytest` unit and end-to-end tests.
- Drafted the structure of `SUBMISSION.md` and cross-checked the generated report counts against the spec.

## What I wrote or decided myself
- Chose Assignment A and opted for SQLite (WAL mode) with stdlib-only Python over Postgres to keep setup zero-config.
- Decided on report-time SQL CTE linking instead of a separate quarantine replay table so out-of-order events and cross-drop orphans resolve cleanly.
- Decided to discard `customer_name` after validation and use keyed HMAC-SHA256 (`phone_hmac`) + masked phones (`phone_masked`) so no plaintext PII touches the DB.

## Where the AI was wrong or unhelpful
- Initially suggested storing `customer_name` encrypted with `Fernet`, which would have added an unnecessary external dependency (`cryptography`) when no report ever needs the raw name—dropped that in favor of validating presence and discarding it.

## How I verified AI-generated code
- Read through every module in `solution/` to verify schema-order validation, merge precedence, and SQL CTE logic.
- Ran `pytest -v solution/tests` (13/13 passing).
- Generated synthetic data with `--seed 42 --scale small`, ingested `drop_1` and `drop_2`, re-ingested `drop_1` to confirm idempotency, and inspected all 5 output files.
