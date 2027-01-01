"""Parse and validate the remote `batch` tool payload."""

from __future__ import annotations

ALLOWED_TOOLS = ("computer", "open", "windows", "desktop")
MAX_ACTIONS = 25


class BatchError(ValueError):
    """Raised when a batch payload is malformed."""


def parse_batch(arguments: dict | None) -> tuple[list[dict], bool]:
    """Return (normalized actions, screenshot flag).

    Each action is `{"tool": name, "arguments": {...}}`. A bare computer action
    such as `{"action": "left_click", "coordinate": [10, 20]}` is accepted and
    treated as the `computer` tool.
    """
    if not isinstance(arguments, dict):
        raise BatchError("batch arguments must be an object")
    raw_actions = arguments.get("actions")
    if not isinstance(raw_actions, list) or not raw_actions:
        raise BatchError("batch needs a non-empty actions array")
    if len(raw_actions) > MAX_ACTIONS:
        raise BatchError(f"batch allows at most {MAX_ACTIONS} actions")

    screenshot = arguments.get("screenshot", True)
    if not isinstance(screenshot, bool):
        raise BatchError("screenshot must be true or false")

    actions = [_normalize_action(item, index) for index, item in enumerate(raw_actions)]
    return actions, screenshot


def _normalize_action(item: object, index: int) -> dict:
    if not isinstance(item, dict):
        raise BatchError(f"actions[{index}] must be an object")
    if "tool" in item:
        tool = item.get("tool")
        if tool not in ALLOWED_TOOLS:
            raise BatchError(
                f"actions[{index}].tool must be one of {', '.join(ALLOWED_TOOLS)}"
            )
        args = item.get("arguments", {})
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise BatchError(f"actions[{index}].arguments must be an object")
        return {"tool": tool, "arguments": dict(args)}
    if "action" in item:
        args = {key: value for key, value in item.items() if key != "tool"}
        return {"tool": "computer", "arguments": args}
    raise BatchError(f"actions[{index}] needs tool or action")
