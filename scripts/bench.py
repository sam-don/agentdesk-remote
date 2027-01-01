#!/usr/bin/env python3
"""Measure action-to-frame latency on this machine.

With no arguments it starts a throwaway server with the synthetic capture
source and the fake stdio server. Pass --url to measure a running server,
such as the installed laptop service:

    python3 scripts/bench.py --url http://127.0.0.1:8765 \
        --token-file ~/.config/agentdesk-remote/token

The token is read from the file or AGENTDESK_REMOTE_TOKEN and never printed.
"""

from __future__ import annotations

import argparse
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


def _post_mcp(
    base: str, token: str, message: dict, session: str | None = None
) -> tuple[dict, str | None]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session:
        headers["Mcp-Session-Id"] = session
    request = urllib.request.Request(
        base.rstrip("/") + "/mcp", data=json.dumps(message).encode(), headers=headers, method="POST"
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
        return (json.loads(body) if body else {}), response.headers.get("Mcp-Session-Id")


def _measure_live(base: str, token: str, samples_n: int) -> dict:
    """Time real MCP calls against a running server."""
    _, session = _post_mcp(
        base,
        token,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "agentdesk-remote-bench", "version": "0"},
            },
        },
    )
    _post_mcp(base, token, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session)

    def call(req_id: int, name: str, arguments: dict) -> tuple[float, dict]:
        started = time.perf_counter()
        reply, _ = _post_mcp(
            base,
            token,
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            session,
        )
        return (time.perf_counter() - started) * 1000, reply.get("result") or {}

    def image_mime(result: dict) -> str | None:
        for item in result.get("content") or []:
            if item.get("type") == "image":
                return item.get("mimeType") or ""
        return None

    results: dict[str, list[float]] = {"screenshot": [], "observe": [], "frame_jpg": []}
    errors: list[str] = []
    mimes: set[str] = set()
    call(2, "desktop", {"action": "status", "screenshot": False})
    for i in range(samples_n):
        ms, result = call(10 + i, "computer", {"action": "screenshot"})
        mime = image_mime(result)
        if result.get("isError") or mime is None:
            errors.append("screenshot")
        else:
            mimes.add(mime)
            results["screenshot"].append(ms)
        ms, result = call(100 + i, "observe", {})
        if result.get("isError") or image_mime(result) is None:
            errors.append("observe")
        else:
            results["observe"].append(ms)
        started = time.perf_counter()
        request = urllib.request.Request(
            base.rstrip("/") + "/frame.jpg", headers={"Authorization": f"Bearer {token}"}
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read()
        if body[:2] == b"\xff\xd8":
            results["frame_jpg"].append((time.perf_counter() - started) * 1000)
        else:
            errors.append("frame_jpg")
    status_req = urllib.request.Request(
        base.rstrip("/") + "/status", headers={"Authorization": f"Bearer {token}"}
    )
    with urllib.request.urlopen(status_req, timeout=10) as response:
        capture = (json.loads(response.read()).get("capture") or {}).get("source")
    return {
        "capture": capture,
        "screenshot_mime": sorted(mimes),
        "errors": {name: errors.count(name) for name in sorted(set(errors))},
        "paths": {
            name: {
                "samples": len(values),
                "p50_ms": round(percentile(values, 50), 2),
                "p95_ms": round(percentile(values, 95), 2),
                "mean_ms": round(statistics.mean(values), 2) if values else None,
            }
            for name, values in results.items()
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="base URL of a running server, e.g. http://127.0.0.1:8765")
    parser.add_argument(
        "--token-file", help="Bearer token file (default ~/.config/agentdesk-remote/token)"
    )
    parser.add_argument("--samples", type=int, default=30)
    args = parser.parse_args()
    if args.url:
        token = os.environ.get("AGENTDESK_REMOTE_TOKEN") or ""
        if not token:
            token_path = Path(
                args.token_file
                or os.environ.get("AGENTDESK_REMOTE_TOKEN_FILE")
                or Path.home() / ".config" / "agentdesk-remote" / "token"
            ).expanduser()
            token = token_path.read_text(encoding="utf-8").strip()
        report = {"host": platform.node(), "label": f"measured against {args.url}", "url": args.url}
        report.update(_measure_live(args.url, token, max(1, args.samples)))
        print(json.dumps(report, indent=2))
        return 0
    return _main_local()


def _main_local() -> int:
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
