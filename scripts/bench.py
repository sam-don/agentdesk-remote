#!/usr/bin/env python3
"""Measure action-to-frame latency on this machine.

Numbers from agentfarm use the synthetic capture source. They are not laptop
Hyprland timings.
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentdesk_remote.bridge import Bridge  # noqa: E402
from agentdesk_remote.capture import CaptureHub  # noqa: E402
from agentdesk_remote.child import StdioChild  # noqa: E402
from agentdesk_remote.config import Settings  # noqa: E402
from agentdesk_remote.http import McpHttpServer  # noqa: E402
from agentdesk_remote.runtime import Runtime  # noqa: E402
from agentdesk_remote.settle import wait_until_settled  # noqa: E402

FAKE = ROOT / "tests" / "fake_stdio_server.py"
TOKEN = "bench-token"


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((p / 100) * (len(ordered) - 1)))))
    return ordered[index]


def main() -> int:
    settings = Settings(token=TOKEN, command=[sys.executable, str(FAKE)])
    child = StdioChild(settings.command, os.environ.copy())
    child.start()
    child.initialize()
    bridge = Bridge(child, settings)
    runtime = Runtime(settings, bridge, CaptureHub(fps=20, source="synthetic"))
    runtime.start()
    httpd = McpHttpServer("127.0.0.1", 0, bridge, TOKEN, runtime)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    url = f"http://{host}:{port}/frame.jpg"
    samples = []
    try:
        time.sleep(0.1)
        for _ in range(30):
            started = time.perf_counter()
            request = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOKEN}"})
            with urllib.request.urlopen(request, timeout=5) as response:
                body = response.read()
            if body[:2] != b"\xff\xd8":
                raise SystemExit("bench frame was not JPEG")
            wait_until_settled(runtime.capture, timeout=0.2, stable_frames=1)
            samples.append((time.perf_counter() - started) * 1000)
    finally:
        httpd.shutdown()
        httpd.server_close()
        runtime.stop()
        child.close()
    report = {
        "host": platform.node(),
        "label": "measured on agentfarm with synthetic frames; not laptop Hyprland",
        "samples": len(samples),
        "p50_ms": round(percentile(samples, 50), 2),
        "p95_ms": round(percentile(samples, 95), 2),
        "mean_ms": round(statistics.mean(samples), 2) if samples else 0,
        "capture": runtime.capture.source_name,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
