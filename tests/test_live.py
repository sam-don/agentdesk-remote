from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from agentdesk_remote.bridge import Bridge
from agentdesk_remote.capture import CaptureHub, probe_backends
from agentdesk_remote.child import StdioChild
from agentdesk_remote.config import Settings
from agentdesk_remote.http import McpHttpServer
from agentdesk_remote.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "tests" / "fake_stdio_server.py"
TOKEN = "live-view-token"


def _open(url: str, token: str | None = TOKEN, data: bytes | None = None, method: str = "GET"):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def test_probe_falls_back_to_synthetic_without_hyprland():
    probe = probe_backends()
    assert probe.chosen in {"grim", "synthetic"}
    names = [item["name"] for item in probe.tried]
    assert "pipewire" in names and "wf-recorder" in names and "grim" in names


def test_capture_hub_emits_frames():
    hub = CaptureHub(fps=20, source="synthetic")
    hub.start()
    try:
        deadline = time.time() + 2
        frame = None
        while time.time() < deadline:
            frame = hub.latest()
            if frame:
                break
            time.sleep(0.02)
        assert frame is not None
        assert frame.jpeg[:2] == b"\xff\xd8"
        assert frame.source == "synthetic"
    finally:
        hub.stop()


def test_viewer_auth_stream_and_control():
    settings = Settings(token=TOKEN, command=[sys.executable, str(FAKE)])
    child = StdioChild(settings.command, os.environ.copy())
    child.start()
    child.initialize()
    bridge = Bridge(child, settings)
    runtime = Runtime(settings, bridge, CaptureHub(fps=15, source="synthetic"))
    runtime.start()
    httpd = McpHttpServer("127.0.0.1", 0, bridge, TOKEN, runtime)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    base = f"http://{host}:{port}"
    try:
        status, _, _ = _open(base + "/", token=None)
        assert status == 302
        status, _, body = _open(base + "/login", token=None)
        assert status == 200
        assert b"Token" in body
        status, _, _ = _open(base + "/frame.jpg", token=None)
        assert status == 401
        deadline = time.time() + 2
        frame_status = 503
        frame_body = b""
        while time.time() < deadline:
            frame_status, headers, frame_body = _open(base + "/frame.jpg")
            if frame_status == 200:
                break
            time.sleep(0.05)
        assert frame_status == 200
        assert frame_body[:2] == b"\xff\xd8"
        status, _, body = _open(base + "/status")
        assert status == 200
        info = json.loads(body)
        assert info["capture"]["source"] == "synthetic"
        status, _, body = _open(base + "/control/pause", data=b"", method="POST")
        assert status == 200
        assert json.loads(body)["paused"] is True
        status, _, body = _open(base + "/", token=TOKEN)
        assert status == 200
        assert b"stream.mjpeg" in body
        assert b"viewport" in body
    finally:
        httpd.shutdown()
        httpd.server_close()
        runtime.stop()
        child.close()
