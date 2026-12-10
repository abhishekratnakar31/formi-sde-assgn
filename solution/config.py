"""Configuration, schema loading, and disposition catalogue."""
from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FieldSpec:
    name: str
    field_type: str
    required: bool
    pii: bool
    reference: bool
    aliases: tuple[str, ...]
    values: tuple[str, ...]
    default: str | None


@dataclass(frozen=True)
class WorkflowSchema:
    workflow_id: str
    description: str
    fields: tuple[FieldSpec, ...]
    reference_field: str


@dataclass(frozen=True)
class DispositionSpec:
    workflow_id: str
    code: str
    label: str
    is_terminal: bool
    is_success: bool


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def default_schemas_dir() -> Path:
    return repo_root() / "assignment-a-data" / "schemas"


def default_db_path() -> Path:
    env_path = os.environ.get("AU_DB_PATH")
    if env_path:
        return Path(env_path)
    return repo_root() / "solution_ledger.db"


def get_pii_secret() -> bytes:
    secret = os.environ.get("AU_PII_SECRET", "au-local-dev-hmac-secret-change-in-prod")
    return secret.encode("utf-8")


def load_schemas(schemas_dir: Path | None = None) -> dict[str, WorkflowSchema]:
    sdir = schemas_dir or default_schemas_dir()
    schemas: dict[str, WorkflowSchema] = {}
    for path in sorted(sdir.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        fields: list[FieldSpec] = []
        ref_field: str | None = None
        for f in raw["fields"]:
            is_ref = bool(f.get("reference", False))
            if is_ref:
                ref_field = f["name"]
            fields.append(
                FieldSpec(
                    name=f["name"],
                    field_type=f["type"],
                    required=bool(f.get("required", False)),
                    pii=bool(f.get("pii", False)),
                    reference=is_ref,
                    aliases=tuple(f.get("aliases", [])),
                    values=tuple(v.lower() for v in f.get("values", [])),
                    default=f.get("default"),
                )
            )
        if ref_field is None:
            raise ValueError(f"Schema {raw['workflow_id']} has no reference field")
        wf_id = raw["workflow_id"]
        schemas[wf_id] = WorkflowSchema(
            workflow_id=wf_id,
            description=raw.get("description", ""),
            fields=tuple(fields),
            reference_field=ref_field,
        )
    return schemas


def load_dispositions(schemas_dir: Path | None = None) -> dict[tuple[str, str], DispositionSpec]:
    sdir = schemas_dir or default_schemas_dir()
    path = sdir / "dispositions.csv"
    dispositions: dict[tuple[str, str], DispositionSpec] = {}
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            wf_id = row["workflow_id"].strip()
            code = row["code"].strip()
            dispositions[(wf_id, code)] = DispositionSpec(
                workflow_id=wf_id,
                code=code,
                label=row["label"].strip(),
                is_terminal=row["is_terminal"].strip().lower() == "true",
                is_success=row["is_success"].strip().lower() == "true",
            )
    return dispositions

