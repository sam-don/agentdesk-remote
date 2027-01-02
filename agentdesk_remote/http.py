"""Streamable HTTP MCP, live viewer, and capture endpoints. Loopback + auth."""

from __future__ import annotations

import json
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .auth import COOKIE_NAME, authorize, request_authorized, tokens_match
from .bind import require_loopback
from .bridge import Bridge
from .child import ChildError
from .identity import IdentityError, load_current, sanitise_name
from .identity_ops import declare_name
from .runtime import Runtime

PROTOCOL_VERSION = "2025-06-18"
ALLOWED_VERSIONS = {"2025-06-18", "2025-03-26", "2024-11-05"}
STATIC_DIR = Path(__file__).resolve().parent / "static"
PUBLIC_PATHS = {"/login"}
MAX_BODY_BYTES = 1_048_576
VIEWER_HEADER = "X-Agentdesk-Viewer"
AGENT_NAME_HEADER = "X-Agent-Name"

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

    def handle_one_request(self) -> None:
        self._body_consumed = False
        super().handle_one_request()

    def do_GET(self) -> None:  # noqa: N802
        path = _normalize(self.path)
        if path == "/login":
            self._static("login.html")
            return
        if path in {"/", "/index.html"}:
            if not self._authed():
                self._redirect(self._external_prefix() + "/login")
                return
            self._static("index.html")
            return
        if path in {"/app.css", "/app.js"}:
            # The viewer assets are harmless, but keep every non-login route behind auth.
            if not self._authed() and path == "/app.js":
                self._unauthorized()
                return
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
        if path == "/identity":
            self._json(200, self._runtime().identity_snapshot(include_avatar=True))
            return
        if path == "/identity/avatar.png":
            self._identity_avatar()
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
            if not self._csrf_ok():
                self._json(403, {"ok": False, "error": "cross-site request refused"})
                return
            action = path.split("/", 2)[-1]
            try:
                snap = self._runtime().control.apply(action)
            except ValueError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            self._json(200, snap)
            self._drain_unread_body()
            return
        if not self._guard_mcp():
            return
        self._apply_agent_name_header()
        raw = self._read_body()
        if raw is None:
            return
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

    def _read_body(self) -> bytes | None:
        """Read a bounded request body. Sends 413/400 and returns None on refusal."""
        self._body_consumed = True
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            self._json(411, {"error": "Content-Length required"})
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            self._json(400, {"error": "invalid Content-Length"})
            return None
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            self._json(413, {"error": "request body too large"})
            return None
        return self.rfile.read(length) if length else b""

    def _login(self) -> None:
        if not self._same_origin_ok():
            self._json(403, {"error": "cross-site login refused"})
            return
        raw = self._read_body()
        if raw is None:
            return
        token = (parse_qs(raw.decode("utf-8", errors="replace")).get("token") or [""])[0]
        if not tokens_match(token, self.server.token):
            self._unauthorized()
            return
        self.send_response(303)
        self.send_header("Location", "./")
        self.send_header("Set-Cookie", self._session_cookie(token))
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
                identity = snap.get("identity") or {}
                self._sse({"type": "identity", "identity": identity})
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

    def _bearer_authed(self) -> bool:
        return authorize(self.headers.get("Authorization"), self.server.token)

    def _https(self) -> bool:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if proto:
            return proto == "https"
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host.endswith(".ts.net")

    def _external_prefix(self) -> str:
        """Path prefix the browser sees. Tailscale Serve strips /agentdesk before proxying."""
        return "/agentdesk" if self._cookie_path() == "/agentdesk" else ""

    def _cookie_path(self) -> str:
        # Tailscale Serve strips /agentdesk before proxying, so also key on the tailnet host.
        raw = urlparse(self.path).path or "/"
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        if raw == "/agentdesk" or raw.startswith("/agentdesk/") or host.endswith(".ts.net"):
            return "/agentdesk"
        return "/"

    def _session_cookie(self, token: str) -> str:
        parts = [
            f"{COOKIE_NAME}={token}",
            "HttpOnly",
            "SameSite=Strict",
            f"Path={self._cookie_path()}",
        ]
        if self._https():
            parts.append("Secure")
        return "; ".join(parts)

    def _same_origin_ok(self) -> bool:
        """Reject browser requests that another site initiated."""
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        if site and site not in {"same-origin", "none"}:
            return False
        origin = self.headers.get("Origin")
        if origin:
            if not _origin_allowed(origin):
                return False
            origin_host = (urlparse(origin).hostname or "").lower()
            host = (self.headers.get("Host") or "").lower()
            if host.startswith("["):
                host = host[1 : host.find("]")]
            else:
                host = host.split(":")[0]
            if origin_host != host:
                return False
        return True

    def _csrf_ok(self) -> bool:
        """Cookie-authenticated viewer POSTs need a same-origin custom header.

        Bearer clients are not driven by a browser cookie, so they skip this.
        """
        if self._bearer_authed():
            return True
        if self.headers.get(VIEWER_HEADER) != "1":
            return False
        return self._same_origin_ok()

    def _drain_unread_body(self) -> None:
        """Discard a request body we will not handle, so keep-alive stays in sync."""
        if getattr(self, "_body_consumed", False):
            return
        self._body_consumed = True
        if self.command not in {"POST", "PUT", "PATCH"}:
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(65536, remaining))
            if not chunk:
                break
            remaining -= len(chunk)

    def _unauthorized(self) -> None:
        self._drain_unread_body()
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

    def _apply_agent_name_header(self) -> None:
        raw = self.headers.get(AGENT_NAME_HEADER)
        if not raw:
            return
        try:
            name = sanitise_name(raw)
        except IdentityError:
            return
        current = load_current()
        if current is not None and current.name == name:
            return
        try:
            declare_name(name)
        except IdentityError:
            return

    def _identity_avatar(self) -> None:
        identity = load_current()
        if identity is None or not identity.avatar_png:
            self._json(404, {"error": "no avatar"})
            return
        data = identity.avatar_png
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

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
        if status >= 400:
            self._drain_unread_body()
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
