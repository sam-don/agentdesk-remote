"""Process-wide runtime shared by MCP, the viewer, and capture."""

from __future__ import annotations

import threading

from .bridge import Bridge
from .capture import CaptureHub
from .config import Settings
from .control import ControlPlane
from .driver import FastDriver
from .identity_ops import apply_current, snapshot
from .safety import SafetyGate


class Runtime:
    def __init__(self, settings: Settings, bridge: Bridge, capture: CaptureHub | None = None):
        self.settings = settings
        self.bridge = bridge
        self.capture = capture or CaptureHub()
        self.control = ControlPlane(bridge)
        self.driver = FastDriver()
        self.safety = SafetyGate()
        self.bridge.runtime = self
        self._stop = threading.Event()
        self._identity_thread: threading.Thread | None = None

    def start(self) -> None:
        self.capture.start()
        apply_current()
        self._stop.clear()
        self._identity_thread = threading.Thread(
            target=self._watch_identity, name="identity-cursor", daemon=True
        )
        self._identity_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._identity_thread is not None:
            self._identity_thread.join(timeout=1.5)
            self._identity_thread = None
        self.capture.stop()
        self.driver.close()

    def identity_snapshot(self, *, include_avatar: bool = False) -> dict:
        return snapshot(include_avatar=include_avatar)

    def _watch_identity(self) -> None:
        # Nested Hyprland is started later by agentdesk with XCURSOR_THEME=AgentDesk.
        # Re-apply the stored identity once that instance exists, without a restart.
        while not self._stop.wait(1.0):
            try:
                apply_current()
            except Exception:
                continue
