from __future__ import annotations

import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

from agentdesk_remote.bridge import Bridge
from agentdesk_remote.child import StdioChild
from agentdesk_remote.config import Settings
from agentdesk_remote.http import McpHttpServer
from agentdesk_remote.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "tests" / "fake_stdio_server.py"
TOKEN = "smoke-test-token"


def _rpc(url: str, payload: dict, token: str | None = TOKEN, session: str | None = None):
    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if session:
        headers["Mcp-Session-Id"] = session
        headers["MCP-Protocol-Version"] = "2025-06-18"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read()
            return response.status, dict(response.headers), json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        body = exc.read()
        parsed = json.loads(body) if body else None
        return exc.code, dict(exc.headers), parsed


def test_mcp_smoke_against_fake_stdio_server():
    settings = Settings(
        token=TOKEN,
        command=[sys.executable, str(FAKE)],
        scale=1.0,
        screenshot_format="jpeg",
    )
    child = StdioChild(settings.command, os.environ.copy())
    child.start()
    child.initialize()
    bridge = Bridge(child, settings)
    runtime = Runtime(settings, bridge)
    runtime.start()
    httpd = McpHttpServer("127.0.0.1", 0, bridge, TOKEN, runtime)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    url = f"http://{host}:{port}/mcp"
    try:
        status, _, _ = _rpc(
            url,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            token=None,
        )
        assert status == 401

        status, _, _ = _rpc(
            url,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            token="wrong",
        )
        assert status == 401

        status, headers, body = _rpc(
            url,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke", "version": "0"},
                },
            },
        )
        assert status == 200
        session = headers.get("Mcp-Session-Id") or headers.get("mcp-session-id")
        assert session
        assert body["result"]["serverInfo"]["name"] == "agentdesk-remote"

        status, _, listed = _rpc(
            url,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            session=session,
        )
        assert status == 200
        names = [tool["name"] for tool in listed["result"]["tools"]]
        assert "computer" in names
        assert "batch" in names

        status, _, shot = _rpc(
            url,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "computer", "arguments": {"action": "screenshot"}},
            },
            session=session,
        )
        assert status == 200
        image = next(item for item in shot["result"]["content"] if item["type"] == "image")
        assert image["mimeType"] in {"image/jpeg", "image/png"}

        status, _, skipped = _rpc(
            url,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "computer",
                    "arguments": {
                        "action": "left_click",
                        "coordinate": [3, 4],
                        "screenshot": False,
                    },
                },
            },
            session=session,
        )
        assert status == 200
        assert all(item["type"] != "image" for item in skipped["result"]["content"])

        status, _, batched = _rpc(
            url,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "batch",
                    "arguments": {
                        "actions": [
                            {"action": "left_click", "coordinate": [3, 4]},
                            {"action": "type", "text": "hi"},
                        ]
                    },
                },
            },
            session=session,
        )
        assert status == 200
        assert any(item["type"] == "image" for item in batched["result"]["content"])
        assert "Batch" in batched["result"]["content"][0]["text"]
    finally:
        httpd.shutdown()
        httpd.server_close()
        runtime.stop()
        child.close()
