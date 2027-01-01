"""Streamable HTTP MCP endpoint with Bearer auth, bound to loopback."""

from __future__ import annotations

import json
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from .auth import authorize
from .bind import require_loopback
from .bridge import Bridge
from .child import ChildError

PROTOCOL_VERSION = "2025-06-18"
ALLOWED_VERSIONS = {"2025-06-18", "2025-03-26", "2024-11-05"}


class McpHttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, host: str, port: int, bridge: Bridge, token: str):
        require_loopback(host)
        super().__init__((host, port), McpHandler)
        self.bridge = bridge
        self.token = token
        self.sessions: set[str] = set()


class McpHandler(BaseHTTPRequestHandler):
    server: McpHttpServer
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("agentdesk-remote: " + (fmt % args) + "\n")

    def do_POST(self) -> None:  # noqa: N802
        if not self._guard():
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

    def do_GET(self) -> None:  # noqa: N802
        if not self._guard():
            return
        self._json(405, {"error": "SSE stream not offered"})

    def do_DELETE(self) -> None:  # noqa: N802
        if not self._guard():
            return
        session_id = self.headers.get("Mcp-Session-Id")
        if session_id:
            self.server.sessions.discard(session_id)
        # HTTP session teardown must not stop the desktop or the stdio child.
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_notification(self, message: dict) -> None:
        if not self._require_session():
            return
        self.send_response(202)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _guard(self) -> bool:
        parsed = urlparse(self.path)
        if parsed.path.rstrip("/") != "/mcp":
            self._json(404, {"error": "not found"})
            return False
        if not authorize(self.headers.get("Authorization"), self.server.token):
            self.send_response(401)
            self.send_header("WWW-Authenticate", "Bearer")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False
        if not _origin_allowed(self.headers.get("Origin")):
            self._json(403, {"error": "origin not allowed"})
            return False
        return True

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

    def _json(self, status: int, payload: dict, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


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


def serve(bridge: Bridge, host: str, port: int, token: str) -> McpHttpServer:
    require_loopback(host)
    if not token:
        raise RuntimeError("Bearer token missing")
    httpd = McpHttpServer(host, port, bridge, token)
    print(f"agentdesk-remote listening on http://{host}:{port}/mcp", file=sys.stderr)
    return httpd
