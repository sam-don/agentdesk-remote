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
    fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


SECRET_WORDS = ("token", "authorization", "password", "secret", "key", "cookie")
TYPED_WORDS = ("text", "typed", "keys", "command", "goal", "url")


def _scrub(value, key: str = ""):
    lowered = str(key).lower()
    if any(word in lowered for word in SECRET_WORDS):
        return "[redacted]"
    if any(word in lowered for word in TYPED_WORDS) and not isinstance(value, (dict, list)):
        return "[redacted]" if value not in (None, "") else value
    if isinstance(value, dict):
        return {k: _scrub(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(item, key) for item in value]
    return value
