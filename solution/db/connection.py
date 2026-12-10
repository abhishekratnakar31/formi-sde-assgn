"""SQLite connection, schema initialization, and counter helpers."""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from solution.config import DispositionSpec


def get_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA cache_size=-65536;")  # ~64 MB cache
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(conn: sqlite3.Connection, dispositions: dict[tuple[str, str], DispositionSpec]) -> None:
    schema_path = Path(__file__).resolve().parent / "schema.sql"
    conn.executescript(schema_path.read_text(encoding="utf-8"))
    with conn:
        conn.executemany(
            """
            INSERT INTO dispositions (workflow_id, code, label, is_terminal, is_success)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(workflow_id, code) DO UPDATE SET
                label = excluded.label,
                is_terminal = excluded.is_terminal,
                is_success = excluded.is_success
            """,
            [
                (d.workflow_id, d.code, d.label, 1 if d.is_terminal else 0, 1 if d.is_success else 0)
                for d in dispositions.values()
            ],
        )


def file_sha256(path: Path) -> str:
    """Return the SHA-256 hex digest of a file for content-based idempotency."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def increment_counters(conn: sqlite3.Connection, deltas: dict[str, int]) -> None:
    rows = [(k, v) for k, v in deltas.items() if v != 0]
    if not rows:
        return
    conn.executemany(
        """
        INSERT INTO pipeline_counters (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = pipeline_counters.value + excluded.value
        """,
        rows,
    )

