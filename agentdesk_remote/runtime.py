"""Process-wide runtime shared by MCP, the viewer, and capture."""

from __future__ import annotations

from .bridge import Bridge
from .capture import CaptureHub
from .config import Settings
from .control import ControlPlane
from .driver import FastDriver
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

    def start(self) -> None:
        self.capture.start()

    def stop(self) -> None:
        self.capture.stop()
        self.driver.close()
