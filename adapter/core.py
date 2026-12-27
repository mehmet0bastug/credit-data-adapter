"""Typed wrapper around the Rust core: NDJSON files in, COPY files and a report out."""

import json
from pathlib import Path

import rust_core

from adapter.contracts import CONTRACTS_DIR, DATASETS

fold = rust_core.fold


def process(
    tenant: str,
    loan_type: str,
    version: int,
    workdir: Path,
    extra_mappings: dict[str, dict[str, str]] | None = None,
) -> dict:
    request = {
        "tenant_id": tenant,
        "loan_type": loan_type,
        "version": version,
        "extra_mappings": extra_mappings or {},
    }
    for dataset in DATASETS:
        request[dataset] = {
            "contract": (CONTRACTS_DIR / f"{loan_type.lower()}_{dataset}.toml").read_text(encoding="utf-8"),
            "input": str(workdir / f"{dataset}.ndjson"),
            "output": str(workdir / f"{dataset}.copy"),
        }
    return json.loads(rust_core.process(json.dumps(request)))
