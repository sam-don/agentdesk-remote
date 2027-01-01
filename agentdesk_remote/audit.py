"""Append-only JSONL audit log. Tokens are never written."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path


def audit_path() -> Path:
    data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    path = Path(data_home) / "agentdesk-remote" / "audit.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def write_event(kind: str, detail: dict, path: Path | None = None) -> None:
    record = {"ts": time.time(), "kind": kind, "detail": _scrub(detail)}
    target = path or audit_path()
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _scrub(detail: dict) -> dict:
    cleaned = {}
    for key, value in detail.items():
        lowered = str(key).lower()
        if any(word in lowered for word in ("token", "authorization", "password", "secret", "key")):
            cleaned[key] = "[redacted]"
        else:
            cleaned[key] = value
    return cleaned
