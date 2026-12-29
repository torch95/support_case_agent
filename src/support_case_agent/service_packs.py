"""Loader for declarative multi-service GCP support case automation service packs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_PACKS_DIR = Path(__file__).resolve().parents[2] / "service_packs"


def load_service_packs(packs_dir: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Load all JSON service pack definitions indexed by ``service_key``."""
    target = Path(packs_dir) if packs_dir else DEFAULT_PACKS_DIR
    packs: dict[str, dict[str, Any]] = {}
    if not target.exists():
        return packs
    for path in sorted(target.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        key = str(data.get("service_key", "")).strip()
        if key:
            packs[key] = data
    return packs
