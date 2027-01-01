"""Confirmation gates for send, delete, and pay-like actions."""

from __future__ import annotations

import re
import threading
import uuid

RISKY = re.compile(
    r"\b(send|delete|remove|pay|payment|purchase|buy|transfer|checkout|submit order)\b",
    re.IGNORECASE,
)


class SafetyGate:
    def __init__(self):
        self._lock = threading.Lock()
        self.pending: dict[str, dict] = {}

    def needs_confirm(self, tool: str, arguments: dict) -> str | None:
        blob = " ".join(
            str(arguments.get(key) or "")
            for key in ("action", "text", "url", "command", "goal")
        )
        if tool in {"computer", "open", "act", "batch"} and RISKY.search(blob):
            return RISKY.search(blob).group(1).lower()
        return None

    def hold(self, tool: str, arguments: dict, reason: str) -> dict:
        token = uuid.uuid4().hex[:12]
        with self._lock:
            self.pending[token] = {"tool": tool, "arguments": arguments, "reason": reason}
        return {
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"Paused for review before a {reason}-like action. "
                        f"Call confirm with id {token} to proceed, or ignore to cancel."
                    ),
                }
            ],
            "needs_confirm": token,
        }

    def pop(self, confirm_id: str) -> dict | None:
        with self._lock:
            return self.pending.pop(confirm_id, None)
