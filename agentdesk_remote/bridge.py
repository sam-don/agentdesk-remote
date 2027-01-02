"""MCP method proxy: JPEG, skip-screenshot, batch, and coordinate mapping."""

from __future__ import annotations

import base64
import copy
import json
import re
from typing import Any

from .act import ActError, run_act
from .audit import write_event
from .batch import BatchError, parse_batch
from .child import ChildError, StdioChild
from .config import Settings
from .coords import map_args_to_desktop, map_to_screenshot
from .elements import list_elements
from .identity import IdentityError, format_action, load_current
from .identity_ops import IDENTITY_TOOL, apply_current, handle_tool
from .images import convert_to_jpeg, grim_jpeg, image_size, nested_wayland_display
from .settle import wait_until_settled

SCREENSHOT_PROP = {
    "type": "boolean",
    "description": "If false, omit the follow-up screenshot. Default true.",
}

BATCH_TOOL = {
    "name": "batch",
    "description": (
        "Run several sandbox actions in order, then optionally take one screenshot. "
        "Each item is {tool, arguments} or a bare computer action with an `action` field. "
        "Coordinates are pixels in the latest screenshot."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "actions": {
                "type": "array",
                "minItems": 1,
                "maxItems": 25,
                "items": {"type": "object"},
                "description": "Actions to run. Intermediate screenshots are omitted.",
            },
            "screenshot": {
                "type": "boolean",
                "description": "If true (default), return one screenshot after the last action.",
            },
        },
        "required": ["actions"],
    },
}

COORD_TEXT = re.compile(r"\[(-?\d+),\s*(-?\d+)\]")


class Bridge:
    def __init__(self, child: StdioChild, settings: Settings):
        self.child = child
        self.settings = settings
        self.scale = settings.scale
        self.screen_width = settings.screen_width
        self.screen_height = settings.screen_height
        self.runtime = None

    def handle(self, method: str, params: dict | None) -> Any:
        params = params or {}
        if method == "initialize":
            result = self.child.initialize(params.get("clientInfo") or {})
            return self._rewrite_initialize(result)
        if method == "ping":
            return self.child.request("ping", {})
        if method == "tools/list":
            result = self.child.request("tools/list", params)
            return self._rewrite_tools(result)
        if method == "tools/call":
            return self._call_tool(params)
        raise KeyError(method)

    def _rewrite_initialize(self, result: dict) -> dict:
        rewritten = dict(result)
        extra = (
            "\nThis remote connector returns JPEG screenshots by default. "
            "Coordinates are pixels in the latest screenshot. "
            "Use the batch tool for several actions and one screenshot. "
            "Pass screenshot=false on intermediate steps when you already know the next action.\n"
        )
        rewritten["instructions"] = (result.get("instructions") or "") + extra
        info = dict(result.get("serverInfo") or {})
        info["name"] = "agentdesk-remote"
        rewritten["serverInfo"] = info
        return rewritten

    def _rewrite_tools(self, result: dict) -> dict:
        tools = []
        has_computer = False
        for tool in result.get("tools") or []:
            tool = copy.deepcopy(tool)
            name = tool.get("name")
            if name == "computer":
                has_computer = True
            schema = tool.setdefault("inputSchema", {"type": "object", "properties": {}})
            props = schema.setdefault("properties", {})
            if name in {"computer", "open", "windows", "desktop"}:
                props.setdefault("screenshot", SCREENSHOT_PROP)
            tools.append(tool)
        if has_computer:
            tools.append(copy.deepcopy(BATCH_TOOL))
            tools.append(
                {
                    "name": "observe",
                    "description": (
                        "Return the latest live frame and whether the sandbox changed. "
                        "Use this instead of asking for a screenshot after every action."
                    ),
                    "inputSchema": {"type": "object", "properties": {}},
                }
            )
            tools.append(
                {
                    "name": "annotate",
                    "description": (
                        "Draw circles, arrows, boxes, or labels on the live viewer "
                        "to guide the user. Pass shapes=[] to clear."
                    ),
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "shapes": {
                                "type": "array",
                                "items": {"type": "object"},
                            }
                        },
                        "required": ["shapes"],
                    },
                }
            )
            tools.append(
                {
                    "name": "confirm",
                    "description": "Approve a held send, delete, or pay-like action by id.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}},
                        "required": ["id"],
                    },
                }
            )
            tools.append(
                {
                    "name": "act",
                    "description": (
                        "Run a local vision loop toward a goal. Needs "
                        "AGENTDESK_REMOTE_VISION_URL. The remote agent supervises; "
                        "this tool returns the micro-step log."
                    ),
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "goal": {"type": "string"},
                            "max_steps": {"type": "integer", "minimum": 1, "maximum": 20},
                        },
                        "required": ["goal"],
                    },
                }
            )
            tools.append(
                {
                    "name": "elements",
                    "description": (
                        "List clickable elements from AT-SPI if a bus is reachable, "
                        "otherwise OCR the latest frame. Click the returned click point."
                    ),
                    "inputSchema": {"type": "object", "properties": {}},
                }
            )
        if not any(tool.get("name") == "identity" for tool in tools):
            tools.append(copy.deepcopy(IDENTITY_TOOL))
        return {"tools": tools}

    def _call_tool(self, params: dict, *, approved: bool = False) -> dict:
        name = params.get("name") or ""
        args = dict(params.get("arguments") or {})
        # Never trust approval flags that arrived over the wire.
        args.pop("confirmed", None)
        blocked = None
        if self.runtime is not None:
            blocked = self.runtime.control.agent_blocked()
        if blocked and name in {"computer", "open", "windows", "batch", "act"}:
            return _error(blocked)
        if name == "confirm":
            return self._confirm(args)
        if name == "annotate":
            return self._annotate(args)
        if name == "identity":
            return self._identity(args)
        try:
            apply_current()
        except Exception:
            pass
        if self.runtime is not None and name != "confirm" and not approved:
            reason = self._needs_confirm(name, args)
            if reason:
                held = self.runtime.safety.hold(name, args, reason)
                write_event("confirm_hold", {"tool": name, "reason": reason})
                return held
        if self.runtime is not None:
            self.runtime.control.record(format_action(load_current(), name, args))
            write_event("tool", {"tool": name, "action": args.get("action")})
        if name == "batch":
            return self._call_batch(args)
        if name == "observe":
            return self._observe()
        if name == "elements":
            return self._elements()
        if name == "act":
            return self._act(args)
        want_shot = args.pop("screenshot", True)
        if want_shot is None:
            want_shot = True
        if not isinstance(want_shot, bool):
            return _error("screenshot must be true or false")
        args = self._map_in(args)
        if name == "computer" and args.get("action") == "screenshot":
            captured = self._capture_jpeg()
            if captured is not None:
                return captured
        try:
            result = self.child.request("tools/call", {"name": name, "arguments": args})
        except ChildError as exc:
            return _error(str(exc))
        if want_shot and self.runtime is not None:
            wait_until_settled(self.runtime.capture)
            observed = self._observe()
            text = _content_text(result)
            content = [{"type": "text", "text": text}] if text else []
            content.extend(observed.get("content") or [])
            rewritten = dict(result)
            rewritten["content"] = content or observed.get("content")
            return rewritten
        return self._rewrite_result(result, want_screenshot=want_shot, action=args.get("action"))

    def _needs_confirm(self, name: str, args: dict) -> str | None:
        safety = self.runtime.safety
        if name == "batch":
            try:
                actions, _ = parse_batch(args)
            except BatchError:
                return None
            for item in actions:
                reason = safety.needs_confirm(item["tool"], item["arguments"])
                if reason:
                    return reason
            return None
        return safety.needs_confirm(name, args)

    def _call_batch(self, args: dict) -> dict:
        try:
            actions, want_shot = parse_batch(args)
        except BatchError as exc:
            return _error(str(exc))
        notes = []
        for index, item in enumerate(actions):
            tool = item["tool"]
            call_args = self._map_in(dict(item["arguments"]))
            call_args.pop("screenshot", None)
            try:
                result = self.child.request("tools/call", {"name": tool, "arguments": call_args})
            except ChildError as exc:
                return _error(f"batch stopped at actions[{index}]: {exc}")
            if result.get("isError"):
                text = _content_text(result) or "action failed"
                return {
                    "content": [
                        {
                            "type": "text",
                            "text": f"batch stopped at actions[{index}]: {text}",
                        }
                    ],
                    "isError": True,
                }
            note = _content_text(result)
            if note:
                notes.append(note)
        summary = "Batch:\n" + "\n".join(notes) if notes else "Batch done."
        content: list[dict] = [{"type": "text", "text": summary}]
        if want_shot:
            shot = self._screenshot_content()
            if shot is not None:
                content.extend(shot)
        return {"content": content}

    def _observe(self) -> dict:
        if self.runtime is None:
            return _error("live capture is not running")
        frame = self.runtime.capture.latest()
        if frame is None:
            return _error("no frame yet")
        return {
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"Frame {frame.seq} {frame.width}x{frame.height} "
                        f"from {frame.source}."
                    ),
                },
                {
                    "type": "image",
                    "data": base64.b64encode(frame.jpeg).decode("ascii"),
                    "mimeType": "image/jpeg",
                },
            ]
        }

    def _identity(self, args: dict) -> dict:
        try:
            result = handle_tool(args)
        except IdentityError as exc:
            return _error(str(exc))
        if self.runtime is not None:
            identity = load_current()
            label = identity.name if identity else "cleared"
            self.runtime.control.record(f"identity {label}")
        return result

    def _annotate(self, args: dict) -> dict:
        shapes = args.get("shapes")
        if not isinstance(shapes, list):
            return _error("annotate needs a shapes array")
        if self.runtime is None:
            return _error("viewer runtime is not running")
        cleaned = [shape for shape in shapes if isinstance(shape, dict)]
        self.runtime.control.set_annotations(cleaned)
        write_event("annotate", {"count": len(cleaned)})
        return {"content": [{"type": "text", "text": f"Annotated {len(cleaned)} shape(s)."}]}

    def _confirm(self, args: dict) -> dict:
        if self.runtime is None:
            return _error("safety gate is not running")
        held = self.runtime.safety.pop(str(args.get("id") or ""))
        if not held:
            return _error("unknown or expired confirm id")
        write_event("confirm", {"tool": held["tool"], "reason": held["reason"]})
        return self._call_tool(
            {"name": held["tool"], "arguments": dict(held["arguments"])}, approved=True
        )

    def _act(self, args: dict) -> dict:
        try:
            report = run_act(
                str(args.get("goal") or ""),
                observe=self._observe,
                execute=lambda tool, arguments: self._call_tool(
                    {"name": tool, "arguments": arguments}
                ),
                max_steps=int(args.get("max_steps") or 8),
            )
        except (ActError, ValueError) as exc:
            return _error(str(exc))
        content = [{"type": "text", "text": json.dumps(report)}]
        observed = self._observe()
        content.extend(
            item for item in observed.get("content") or [] if item.get("type") == "image"
        )
        return {"content": content}

    def _elements(self) -> dict:
        jpeg = None
        if self.runtime is not None and self.runtime.capture.latest():
            jpeg = self.runtime.capture.latest().jpeg
        payload = list_elements(jpeg)
        return {"content": [{"type": "text", "text": json.dumps(payload)}]}

    def _screenshot_content(self) -> list[dict] | None:
        captured = self._capture_jpeg()
        if captured is not None:
            return captured.get("content")
        try:
            result = self.child.request(
                "tools/call", {"name": "computer", "arguments": {"action": "screenshot"}}
            )
        except ChildError:
            return None
        rewritten = self._rewrite_result(result, want_screenshot=True, action="screenshot")
        return rewritten.get("content")

    def _capture_jpeg(self) -> dict | None:
        if self.settings.screenshot_format != "jpeg":
            return None
        display = nested_wayland_display()
        if not display:
            return None
        try:
            jpeg = grim_jpeg(
                display,
                quality=self.settings.jpeg_quality,
                scale=self.scale,
            )
        except (RuntimeError, OSError):
            return None
        size = image_size(jpeg)
        if size:
            self.screen_width = int(round(size[0] / self.scale)) if self.scale else size[0]
            self.screen_height = int(round(size[1] / self.scale)) if self.scale else size[1]
        width = size[0] if size else int(round(self.screen_width * self.scale))
        height = size[1] if size else int(round(self.screen_height * self.scale))
        return {
            "content": [
                {"type": "text", "text": f"Screen {width}x{height}."},
                {
                    "type": "image",
                    "data": base64.b64encode(jpeg).decode("ascii"),
                    "mimeType": "image/jpeg",
                },
            ]
        }

    def _map_in(self, args: dict) -> dict:
        if self.scale == 1.0:
            return args
        return map_args_to_desktop(args, self.scale, self.screen_width, self.screen_height)

    def _rewrite_result(self, result: dict, want_screenshot: bool, action: str | None) -> dict:
        content = []
        for item in result.get("content") or []:
            if item.get("type") == "image":
                if not want_screenshot:
                    continue
                content.append(self._rewrite_image(item))
                continue
            if item.get("type") == "text" and action == "cursor_position" and self.scale != 1.0:
                mapped = self._map_cursor_text(item.get("text") or "")
                content.append({"type": "text", "text": mapped})
                continue
            content.append(item)
        rewritten = dict(result)
        rewritten["content"] = content
        return rewritten

    def _rewrite_image(self, item: dict) -> dict:
        raw = base64.b64decode(item.get("data") or "")
        size = image_size(raw)
        if size and self.scale == 1.0:
            self.screen_width, self.screen_height = size
        if self.settings.screenshot_format != "jpeg":
            return item
        converted, out_mime = convert_to_jpeg(raw, self.settings.jpeg_quality, self.scale)
        if self.scale != 1.0 and size:
            self.screen_width, self.screen_height = size
        return {
            "type": "image",
            "data": base64.b64encode(converted).decode("ascii"),
            "mimeType": out_mime,
        }

    def _map_cursor_text(self, text: str) -> str:
        def repl(match: re.Match[str]) -> str:
            x, y = map_to_screenshot(
                int(match.group(1)),
                int(match.group(2)),
                self.scale,
                self.screen_width,
                self.screen_height,
            )
            return f"[{x}, {y}]"

        return COORD_TEXT.sub(repl, text)


def _content_text(result: dict) -> str:
    parts = [
        item.get("text") or ""
        for item in result.get("content") or []
        if item.get("type") == "text"
    ]
    return " ".join(part for part in parts if part).strip()


def _error(message: str) -> dict:
    return {"content": [{"type": "text", "text": f"Error: {message}"}], "isError": True}
