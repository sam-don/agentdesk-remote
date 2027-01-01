#!/usr/bin/env python3
"""Tiny MCP stdio server used by the HTTP smoke test."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pngutil import make_png  # noqa: E402

PNG = make_png()
CALLS: list[dict] = []

TOOLS = [
    {
        "name": "computer",
        "description": "fake computer",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "coordinate": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["action"],
        },
    },
    {
        "name": "windows",
        "description": "fake windows",
        "inputSchema": {
            "type": "object",
            "properties": {"action": {"type": "string"}},
            "required": ["action"],
        },
    },
]


def image_result(note: str) -> dict:
    return {
        "content": [
            {"type": "text", "text": note},
            {
                "type": "image",
                "data": base64.b64encode(PNG).decode("ascii"),
                "mimeType": "image/png",
            },
        ]
    }


def handle(message: dict) -> dict | None:
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "fake-agentdesk", "version": "0"},
            "instructions": "fake desktop",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        CALLS.append(params)
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "computer":
            action = args.get("action")
            if action == "cursor_position":
                return {"content": [{"type": "text", "text": "Cursor at [10, 20]."}]}
            coord = args.get("coordinate")
            note = f"{action} at {coord}." if coord else f"{action}."
            return image_result(note)
        if name == "windows":
            return {"content": [{"type": "text", "text": "[]"}]}
        return {"content": [{"type": "text", "text": f"Unknown tool {name}"}], "isError": True}
    raise KeyError(method)


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" not in message:
            continue
        reply = {"jsonrpc": "2.0", "id": message["id"]}
        try:
            reply["result"] = handle(message)
        except KeyError:
            reply["error"] = {
                "code": -32601,
                "message": f"Method not found: {message.get('method')}",
            }
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
