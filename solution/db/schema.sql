-- Database schema for Assignment A: Interaction Ledger & Reporting Pipeline

CREATE TABLE IF NOT EXISTS ingested_files (
    file_key TEXT PRIMARY KEY,
    drop_name TEXT NOT NULL,
    file_type TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id TEXT NOT NULL,
    phone_hmac TEXT NOT NULL,
    phone_masked TEXT NOT NULL,
    external_ref TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    attributes_json TEXT NOT NULL,
    UNIQUE(workflow_id, phone_hmac)
);

CREATE INDEX IF NOT EXISTS idx_leads_wf_batch ON leads(workflow_id, batch_id);
CREATE INDEX IF NOT EXISTS idx_leads_wf_ref ON leads(workflow_id, external_ref);

CREATE TABLE IF NOT EXISTS lead_rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    row_number INTEGER NOT NULL,
    reason TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rejections_sort ON lead_rejections(workflow_id, batch_id, row_number);

CREATE TABLE IF NOT EXISTS interaction_ledger (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    phone_hmac TEXT,
    occurred_at_ist TEXT NOT NULL,
    occurred_date_ist TEXT NOT NULL,
    disposition_code TEXT,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ledger_wf_phone ON interaction_ledger(workflow_id, phone_hmac);
CREATE INDEX IF NOT EXISTS idx_ledger_wf_call ON interaction_ledger(workflow_id, call_id);
CREATE INDEX IF NOT EXISTS idx_ledger_event_type ON interaction_ledger(event_type);

CREATE TABLE IF NOT EXISTS seen_ignored_events (
    event_id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS pipeline_counters (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS dispositions (
    workflow_id TEXT NOT NULL,
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    is_terminal INTEGER NOT NULL,
    is_success INTEGER NOT NULL,
    PRIMARY KEY (workflow_id, code)
);

