"""Streamable HTTP MCP, live viewer, and capture endpoints. Loopback + auth."""

from __future__ import annotations

import json
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .auth import COOKIE_NAME, request_authorized, tokens_match
from .bind import require_loopback
from .bridge import Bridge
from .child import ChildError
from .runtime import Runtime

PROTOCOL_VERSION = "2025-06-18"
ALLOWED_VERSIONS = {"2025-06-18", "2025-03-26", "2024-11-05"}
STATIC_DIR = Path(__file__).resolve().parent / "static"
PUBLIC_PATHS = {"/login"}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}


class McpHttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        host: str,
        port: int,
        bridge: Bridge,
        token: str,
        runtime: Runtime | None = None,
    ):
        require_loopback(host)
        super().__init__((host, port), McpHandler)
        self.bridge = bridge
        self.token = token
        self.sessions: set[str] = set()
        self.runtime = runtime


class McpHandler(BaseHTTPRequestHandler):
    server: McpHttpServer
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("agentdesk-remote: " + (fmt % args) + "\n")

    def do_GET(self) -> None:  # noqa: N802
        path = _normalize(self.path)
        if path == "/login":
            self._static("login.html")
            return
        if path in {"/", "/index.html"}:
            if not self._authed():
                self._redirect("/login")
                return
            self._static("index.html")
            return
        if path in {"/app.css", "/app.js"}:
            self._static(path.lstrip("/"))
            return
        if not self._guard_api(path):
            return
        if path == "/mcp":
            self._json(405, {"error": "SSE stream not offered"})
            return
        if path == "/stream.mjpeg":
            self._mjpeg()
            return
        if path == "/frame.jpg":
            self._frame()
            return
        if path == "/observe":
            self._observe()
            return
        if path == "/status":
            self._json(200, self._runtime().control.snapshot() | {"capture": self._capture_info()})
            return
        if path == "/annotations":
            self._json(200, {"shapes": self._runtime().control.annotations})
            return
        if path == "/webrtc":
            self._json(
                501,
                {
                    "error": "WebRTC is not enabled",
                    "fallback": "mjpeg",
                    "reason": (
                        "aiortc/GStreamer are optional and nested PipeWire capture "
                        "on Hyprland 0.57 is unverified; MJPEG is the supported live view"
                    ),
                },
            )
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = _normalize(self.path)
        if path == "/login":
            self._login()
            return
        if path.startswith("/control/"):
            if not self._authed():
                self._unauthorized()
                return
            action = path.split("/", 2)[-1]
            try:
                snap = self._runtime().control.apply(action)
            except ValueError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            self._json(200, snap)
            return
        if not self._guard_mcp():
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            message = json.loads(raw.decode("utf-8") or "null")
        except ValueError:
            self._json(400, {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}})
            return
        if not isinstance(message, dict):
            self._json(
                400,
                {"jsonrpc": "2.0", "error": {"code": -32600, "message": "Invalid Request"}},
            )
            return
        method = message.get("method")
        if "id" not in message:
            self._handle_notification(message)
            return
        if method != "initialize" and not self._require_session():
            return
        if method != "initialize" and not self._check_protocol_version():
            return
        try:
            result = self.server.bridge.handle(method, message.get("params") or {})
        except ChildError as exc:
            self._json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32000, "message": str(exc)},
                },
            )
            return
        except KeyError:
            self._json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                },
            )
            return
        headers = {}
        if method == "initialize":
            session_id = uuid.uuid4().hex
            self.server.sessions.add(session_id)
            headers["Mcp-Session-Id"] = session_id
        self._json(200, {"jsonrpc": "2.0", "id": message["id"], "result": result}, headers)

    def do_DELETE(self) -> None:  # noqa: N802
        if not self._guard_mcp():
            return
        session_id = self.headers.get("Mcp-Session-Id")
        if session_id:
            self.server.sessions.discard(session_id)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _login(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        token = (parse_qs(raw).get("token") or [""])[0]
        if not tokens_match(token, self.server.token):
            self._unauthorized()
            return
        self.send_response(303)
        self.send_header("Location", "./")
        self.send_header(
            "Set-Cookie",
            f"{COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/",
        )
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _mjpeg(self) -> None:
        runtime = self._runtime()
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.end_headers()
        last = 0
        try:
            while True:
                frame = runtime.capture.latest()
                if frame and frame.seq != last:
                    last = frame.seq
                    header = (
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(frame.jpeg)).encode()
                        + b"\r\n\r\n"
                    )
                    self.wfile.write(header + frame.jpeg + b"\r\n")
                    self.wfile.flush()
                else:
                    import time

                    time.sleep(0.04)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _frame(self) -> None:
        frame = self._runtime().capture.latest()
        if frame is None:
            self._json(503, {"error": "no frame yet"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(frame.jpeg)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(frame.jpeg)

    def _observe(self) -> None:
        runtime = self._runtime()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        last_seq = 0
        last_log = 0
        try:
            while True:
                frame = runtime.capture.latest()
                snap = runtime.control.snapshot()
                if frame and frame.seq != last_seq:
                    last_seq = frame.seq
                    payload = {
                        "type": "frame",
                        "seq": frame.seq,
                        "changed": True,
                        "source": frame.source,
                        "width": frame.width,
                        "height": frame.height,
                    }
                    self._sse(payload)
                if snap["log"] and len(snap["log"]) != last_log:
                    last_log = len(snap["log"])
                    self._sse({"type": "action", "text": snap["log"][0]["text"]})
                    self._sse({"type": "status", "state": snap["state"]})
                self._sse({"type": "annotate", "shapes": snap["annotations"]})
                import time

                time.sleep(0.12)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _sse(self, payload: dict) -> None:
        self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n")
        self.wfile.flush()

    def _static(self, name: str) -> None:
        path = STATIC_DIR / name
        if not path.is_file():
            self._json(404, {"error": "not found"})
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(path.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle_notification(self, message: dict) -> None:
        if not self._require_session():
            return
        self.send_response(202)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _guard_mcp(self) -> bool:
        path = _normalize(self.path)
        if path != "/mcp":
            self._json(404, {"error": "not found"})
            return False
        if not self._authed():
            self._unauthorized()
            return False
        if not _origin_allowed(self.headers.get("Origin")):
            self._json(403, {"error": "origin not allowed"})
            return False
        return True

    def _guard_api(self, path: str) -> bool:
        if not self._authed():
            self._unauthorized()
            return False
        if not _origin_allowed(self.headers.get("Origin")):
            self._json(403, {"error": "origin not allowed"})
            return False
        return True

    def _authed(self) -> bool:
        return request_authorized(
            self.headers.get("Authorization"),
            self.headers.get("Cookie"),
            self.server.token,
        )

    def _unauthorized(self) -> None:
        self.send_response(401)
        self.send_header("WWW-Authenticate", "Bearer")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _require_session(self) -> bool:
        session_id = self.headers.get("Mcp-Session-Id")
        if not session_id or session_id not in self.server.sessions:
            self._json(400, {"error": "Mcp-Session-Id required"})
            return False
        return True

    def _check_protocol_version(self) -> bool:
        version = self.headers.get("MCP-Protocol-Version")
        if version and version not in ALLOWED_VERSIONS:
            self._json(400, {"error": f"unsupported MCP-Protocol-Version {version}"})
            return False
        return True

    def _runtime(self) -> Runtime:
        if self.server.runtime is None:
            raise RuntimeError("runtime missing")
        return self.server.runtime

    def _capture_info(self) -> dict:
        hub = self._runtime().capture
        frame = hub.latest()
        return {
            "source": hub.source_name,
            "probe": hub.probe.tried,
            "seq": frame.seq if frame else 0,
        }

    def _json(self, status: int, payload: dict, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


def _normalize(raw_path: str) -> str:
    path = urlparse(raw_path).path or "/"
    if path.startswith("/agentdesk"):
        path = path[len("/agentdesk") :] or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return path


def _origin_allowed(origin: str | None) -> bool:
    if not origin:
        return True
    parsed = urlparse(origin)
    host = (parsed.hostname or "").lower()
    if host in {"127.0.0.1", "localhost", "::1"}:
        return True
    if parsed.scheme == "https" and host.endswith(".ts.net"):
        return True
    return False


def serve(
    bridge: Bridge,
    host: str,
    port: int,
    token: str,
    runtime: Runtime | None = None,
) -> McpHttpServer:
    require_loopback(host)
    if not token:
        raise RuntimeError("Bearer token missing")
    httpd = McpHttpServer(host, port, bridge, token, runtime)
    print(f"agentdesk-remote listening on http://{host}:{port}/mcp", file=sys.stderr)
    return httpd
