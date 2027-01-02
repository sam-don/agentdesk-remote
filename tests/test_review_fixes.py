from __future__ import annotations

import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from agentdesk_remote.audit import write_event
from agentdesk_remote.auth import AuthError, load_token
from agentdesk_remote.bridge import Bridge
from agentdesk_remote.capture import CaptureHub
from agentdesk_remote.child import StdioChild
from agentdesk_remote.config import Settings
from agentdesk_remote.http import McpHttpServer
from agentdesk_remote.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "tests" / "fake_stdio_server.py"
TOKEN = "review-token"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _req(url, method="GET", headers=None, data=None):
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


class Server:
    def __enter__(self):
        settings = Settings(token=TOKEN, command=[sys.executable, str(FAKE)])
        self.child = StdioChild(settings.command, os.environ.copy())
        self.child.start()
        self.child.initialize()
        self.bridge = Bridge(self.child, settings)
        self.runtime = Runtime(settings, self.bridge, CaptureHub(fps=15, source="synthetic"))
        self.runtime.start()
        self.httpd = McpHttpServer("127.0.0.1", 0, self.bridge, TOKEN, self.runtime)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        host, port = self.httpd.server_address[:2]
        self.base = f"http://{host}:{port}"
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.runtime.stop()
        self.child.close()


def _login(base, extra=None, host=None, proto=None):
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if host:
        headers["Host"] = host
    if proto:
        headers["X-Forwarded-Proto"] = proto
    headers.update(extra or {})
    return _req(base + "/login", "POST", headers, f"token={TOKEN}".encode())


def test_every_route_requires_auth():
    with Server() as srv:
        for path in (
            "/mcp",
            "/stream.mjpeg",
            "/frame.jpg",
            "/observe",
            "/status",
            "/annotations",
            "/identity",
            "/identity/avatar.png",
            "/webrtc",
            "/agentdesk/mcp",
            "/agentdesk/frame.jpg",
        ):
            status, _, _ = _req(srv.base + path)
            assert status == 401, path
        status, _, _ = _req(srv.base + "/")
        assert status == 302
        status, _, _ = _req(srv.base + "/control/pause", "POST", data=b"")
        assert status == 401
        status, _, _ = _req(
            srv.base + "/mcp", "POST", {"Authorization": "Bearer wrong"}, b"{}"
        )
        assert status == 401
        status, _, _ = _req(srv.base + "/mcp?token=" + TOKEN)
        assert status == 401


def test_login_cookie_flags_and_scope():
    with Server() as srv:
        status, headers, _ = _login(srv.base)
        assert status == 303
        cookie = headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        assert "Secure" not in cookie and "Path=/;" in cookie + ";"
        status, headers, _ = _login(srv.base, host="macbook.tail5a8252.ts.net", proto="https")
        cookie = headers["Set-Cookie"]
        assert "Secure" in cookie and "Path=/agentdesk" in cookie
        status, _, _ = _login(srv.base, extra={"Origin": "https://evil.example"})
        assert status == 403
        status, _, _ = _login(srv.base, extra={"Sec-Fetch-Site": "cross-site"})
        assert status == 403


def test_viewer_post_needs_csrf_header():
    with Server() as srv:
        cookie = {"Cookie": f"agentdesk_remote={TOKEN}"}
        status, _, _ = _req(srv.base + "/control/pause", "POST", cookie, b"")
        assert status == 403
        status, _, body = _req(
            srv.base + "/control/pause",
            "POST",
            cookie | {"X-Agentdesk-Viewer": "1", "Sec-Fetch-Site": "same-origin"},
            b"",
        )
        assert status == 200 and json.loads(body)["paused"] is True
        status, _, _ = _req(
            srv.base + "/control/resume",
            "POST",
            cookie | {"X-Agentdesk-Viewer": "1", "Origin": "https://evil.example"},
            b"",
        )
        assert status == 403
        status, _, _ = _req(
            srv.base + "/control/resume", "POST", {"Authorization": f"Bearer {TOKEN}"}, b""
        )
        assert status == 200


def test_body_limits():
    with Server() as srv:
        import socket
        from urllib.parse import urlparse

        for path, extra in (("/mcp", f"Authorization: Bearer {TOKEN}\r\n"), ("/login", "")):
            parsed = urlparse(srv.base)
            with socket.create_connection((parsed.hostname, parsed.port), timeout=5) as sock:
                sock.sendall(
                    (
                        f"POST {path} HTTP/1.1\r\nHost: {parsed.hostname}\r\n{extra}"
                        "Content-Length: 1100000\r\n\r\n"
                    ).encode()
                )
                reply = sock.recv(200).decode()
            assert " 413 " in reply.splitlines()[0], (path, reply)


def _call(bridge, name, arguments):
    return bridge.handle("tools/call", {"name": name, "arguments": arguments})


def test_confirmed_flag_cannot_skip_gate_and_batch_is_gated():
    with Server() as srv:
        held = _call(
            srv.bridge, "computer", {"action": "type", "text": "send it", "confirmed": True}
        )
        assert "needs_confirm" in held
        held = _call(
            srv.bridge,
            "batch",
            {"actions": [{"action": "type", "text": "delete everything"}], "screenshot": False},
        )
        assert "needs_confirm" in held
        done = _call(srv.bridge, "confirm", {"id": held["needs_confirm"]})
        assert not done.get("isError")
        assert "needs_confirm" not in done


def test_unknown_methods_are_not_forwarded():
    with Server() as srv:
        with pytest.raises(KeyError):
            srv.bridge.handle("shutdown", {})


def test_token_file_must_be_private(tmp_path):
    path = tmp_path / "token"
    path.write_text("abc\n")
    path.chmod(0o644)
    with pytest.raises(AuthError):
        load_token({}, path)
    path.chmod(0o600)
    assert load_token({}, path) == "abc"


def test_audit_redacts_typed_text_and_nested_secrets(tmp_path):
    path = tmp_path / "audit.jsonl"
    write_event(
        "tool",
        {"tool": "computer", "text": "hunter2", "nested": {"api_key": "k", "goal": "pay"}},
        path,
    )
    text = path.read_text()
    assert "hunter2" not in text and '"k"' not in text and "pay" not in text


def test_unread_body_does_not_desync_keepalive():
    import socket
    from urllib.parse import urlparse

    with Server() as srv:
        parsed = urlparse(srv.base)
        body = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
        with socket.create_connection((parsed.hostname, parsed.port), timeout=5) as sock:
            sock.sendall(
                f"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Length: {len(body)}\r\n\r\n".encode()
                + body
                + b"GET /login HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
            )
            data = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
        statuses = [line for line in data.split(b"\r\n") if line.startswith(b"HTTP/")]
        assert statuses[0].split()[1] == b"401", statuses
        assert len(statuses) == 2 and statuses[1].split()[1] == b"200", statuses


def test_login_redirect_is_relative():
    with Server() as srv:
        status, headers, _ = _req(srv.base + "/", headers={})
        assert status == 302 and headers["Location"] == "/login"
        status, headers, _ = _req(
            srv.base + "/agentdesk", headers={"Host": "macbook.tail5a8252.ts.net"}
        )
        assert status == 302 and headers["Location"] == "/agentdesk/login"


def test_capture_follows_sandbox_start(monkeypatch):
    import agentdesk_remote.capture as capture

    monkeypatch.setattr(capture.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(capture, "nested_wayland_display", lambda *a, **k: None)
    hub = CaptureHub(source=None)
    hub.forced_source = False
    hub.source_name = "synthetic"
    hub._grab(0)
    assert hub.source_name == "synthetic"
    monkeypatch.setattr(capture, "nested_wayland_display", lambda *a, **k: "wayland-2")
    monkeypatch.setattr(hub, "_grim", lambda: (b"\xff\xd8", 1280, 800, "grim"))
    hub._grab(1)
    assert hub.source_name == "grim"
    monkeypatch.setattr(capture, "nested_wayland_display", lambda *a, **k: None)
    hub._grab(2)
    assert hub.source_name == "synthetic"
