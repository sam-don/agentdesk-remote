"""Sandbox frame capture.

Preferred path on the laptop is a grim JPEG loop against the nested Wayland
socket. wf-recorder and PipeWire are probed and used only if they start.
This machine (agentfarm) has no Hyprland, so tests and benches use a synthetic
source. Nested PipeWire capture on Hyprland 0.57 is unverified here.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field

from .images import nested_wayland_display
from .jpegmin import solid_jpeg


@dataclass
class Frame:
    jpeg: bytes
    seq: int
    ts: float
    digest: str
    width: int
    height: int
    source: str


@dataclass
class ProbeResult:
    chosen: str
    tried: list[dict] = field(default_factory=list)


class CaptureError(RuntimeError):
    pass


def probe_backends() -> ProbeResult:
    tried = []
    nested = nested_wayland_display()
    for name, available, note in (
        ("pipewire", bool(shutil.which("pw-cli")), "PipeWire tools"),
        ("wf-recorder", bool(shutil.which("wf-recorder")), "wf-recorder binary"),
        ("grim", bool(shutil.which("grim")) and bool(nested), "grim + nested socket"),
        ("synthetic", True, "always available"),
    ):
        tried.append({"name": name, "available": available, "note": note})
    if shutil.which("grim") and nested:
        return ProbeResult("grim", tried)
    return ProbeResult("synthetic", tried)


class CaptureHub:
    def __init__(self, fps: float = 8.0, source: str | None = None):
        self.fps = max(1.0, float(fps))
        self.probe = probe_backends()
        forced = source or os.environ.get("AGENTDESK_REMOTE_CAPTURE")
        self.forced_source = bool(forced)
        self.source_name = forced or self.probe.chosen
        self._lock = threading.Lock()
        self._latest: Frame | None = None
        self._seq = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._listeners: list = []
        self.backend_notes: list[str] = []

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="capture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def latest(self) -> Frame | None:
        with self._lock:
            return self._latest

    def subscribe(self, callback) -> None:
        with self._lock:
            self._listeners.append(callback)

    def _publish(self, frame: Frame) -> None:
        with self._lock:
            previous = self._latest
            self._latest = frame
            listeners = list(self._listeners)
        changed = previous is None or previous.digest != frame.digest
        for callback in listeners:
            try:
                callback(frame, changed)
            except Exception:
                pass

    def _loop(self) -> None:
        interval = 1.0 / self.fps
        tick = 0
        while not self._stop.is_set():
            started = time.time()
            try:
                jpeg, width, height, source = self._grab(tick)
            except Exception as exc:
                note = str(exc)
                if not self.backend_notes or self.backend_notes[-1] != note:
                    self.backend_notes.append(note)
                    del self.backend_notes[:-20]
                jpeg, width, height, source = solid_jpeg(tick=tick), 320, 200, "synthetic"
            self._seq += 1
            frame = Frame(
                jpeg=jpeg,
                seq=self._seq,
                ts=time.time(),
                digest=hashlib.sha256(jpeg).hexdigest(),
                width=width,
                height=height,
                source=source,
            )
            self._publish(frame)
            tick += 1
            delay = interval - (time.time() - started)
            if delay > 0:
                self._stop.wait(delay)

    def _grab(self, tick: int) -> tuple[bytes, int, int, str]:
        # The sandbox may start after this service, or stop when idle. Follow it:
        # use grim whenever the nested socket exists, otherwise synthetic frames.
        if not self.forced_source and self.source_name in {"grim", "synthetic"}:
            wanted = (
                "grim"
                if shutil.which("grim") and nested_wayland_display()
                else "synthetic"
            )
            if wanted != self.source_name:
                self.source_name = wanted
        if self.source_name == "grim":
            return self._grim()
        if self.source_name == "wf-recorder":
            raise CaptureError("wf-recorder streaming is not wired; falling back")
        if self.source_name == "pipewire":
            raise CaptureError("PipeWire nested capture is unverified; falling back")
        jpeg = solid_jpeg(tick=tick)
        return jpeg, 320, 200, "synthetic"

    def _grim(self) -> tuple[bytes, int, int, str]:
        display = nested_wayland_display()
        if not display:
            raise CaptureError("nested Wayland socket not found")
        env = dict(os.environ)
        env["WAYLAND_DISPLAY"] = display
        result = subprocess.run(
            ["grim", "-t", "jpeg", "-q", "70", "-"],
            env=env,
            capture_output=True,
            timeout=2,
            check=False,
        )
        if result.returncode != 0 or result.stdout[:2] != b"\xff\xd8":
            err = result.stderr.decode(errors="replace").strip()
            raise CaptureError(f"grim failed: {err or result.returncode}")
        from .images import jpeg_size

        size = jpeg_size(result.stdout) or (1280, 800)
        return result.stdout, size[0], size[1], "grim"
