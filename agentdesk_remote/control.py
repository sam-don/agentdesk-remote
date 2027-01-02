"""Viewer and safety control plane: pause, takeover, stop, show, hide."""

from __future__ import annotations

import threading
import time
from collections import deque

from .identity_ops import snapshot as identity_snapshot


class ControlPlane:
    def __init__(self, bridge=None):
        self.bridge = bridge
        self._lock = threading.Lock()
        self.paused = False
        self.stopped = False
        self.controller = "agent"
        self.state = "idle"
        self.log: deque[dict] = deque(maxlen=200)
        self.annotations: list[dict] = []

    def snapshot(self) -> dict:
        with self._lock:
            payload = {
                "paused": self.paused,
                "stopped": self.stopped,
                "controller": self.controller,
                "state": self.state,
                "annotations": list(self.annotations),
                "log": list(self.log),
            }
        payload["identity"] = identity_snapshot(include_avatar=True)
        return payload

    def record(self, text: str) -> None:
        with self._lock:
            self.log.appendleft({"ts": time.time(), "text": text})
            self.state = text

    def set_annotations(self, shapes: list[dict]) -> None:
        with self._lock:
            self.annotations = list(shapes)

    def agent_blocked(self) -> str | None:
        with self._lock:
            if self.stopped:
                return "the agent is stopped; resume or hand back from the viewer"
            if self.paused:
                return "the agent is paused"
            if self.controller == "user":
                return "the user has taken over"
            return None

    def apply(self, action: str) -> dict:
        action = action.strip().lower()
        if action == "pause":
            with self._lock:
                self.paused = True
                self.state = "paused"
            self.record("paused")
            return self.snapshot() | {"ok": True}
        if action == "resume":
            with self._lock:
                self.paused = False
                self.stopped = False
                self.state = "running"
            self.record("resumed")
            return self.snapshot() | {"ok": True}
        if action == "stop":
            with self._lock:
                self.stopped = True
                self.paused = True
                self.state = "stopped"
            self._desktop("stop")
            self.record("stopped")
            return self.snapshot() | {"ok": True}
        if action == "takeover":
            with self._lock:
                self.controller = "user"
                self.paused = True
                self.state = "user"
            self._desktop("handover")
            self.record("takeover")
            return self.snapshot() | {"ok": True}
        if action in {"release", "handback", "reclaim"}:
            with self._lock:
                self.controller = "agent"
                self.paused = False
                self.stopped = False
                self.state = "running"
            self._desktop("reclaim")
            self.record("hand back")
            return self.snapshot() | {"ok": True}
        if action in {"show", "hide"}:
            self._desktop(action)
            self.record(action)
            return self.snapshot() | {"ok": True}
        raise ValueError(f"unknown control action {action!r}")

    def _desktop(self, action: str) -> None:
        if self.bridge is None:
            return
        try:
            self.bridge.child.request(
                "tools/call",
                {"name": "desktop", "arguments": {"action": action, "screenshot": False}},
            )
        except Exception:
            # Fake stdio servers and a stopped desktop should not break the viewer.
            pass
