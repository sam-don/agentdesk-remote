"""Local act(goal) loop against an OpenAI-compatible vision endpoint."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable


class ActError(RuntimeError):
    pass


# act drives the sandbox only; it cannot confirm held actions or call wrapper tools.
ACT_TOOLS = {"computer", "open", "windows", "desktop"}


def vision_config(environ: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ if environ is None else environ
    return {
        "url": (env.get("AGENTDESK_REMOTE_VISION_URL") or "").rstrip("/"),
        "key": env.get("AGENTDESK_REMOTE_VISION_KEY") or "",
        "model": env.get("AGENTDESK_REMOTE_VISION_MODEL") or "gpt-4.1-mini",
    }


def run_act(
    goal: str,
    *,
    observe: Callable[[], dict],
    execute: Callable[[str, dict], dict],
    max_steps: int = 8,
    environ: dict[str, str] | None = None,
    transport: Callable[[dict, dict], dict] | None = None,
) -> dict:
    if not goal or not str(goal).strip():
        raise ActError("act needs a goal")
    cfg = vision_config(environ)
    if not cfg["url"] and transport is None:
        raise ActError(
            "set AGENTDESK_REMOTE_VISION_URL to an OpenAI-compatible endpoint "
            "before calling act"
        )
    steps = []
    for index in range(max(1, min(int(max_steps), 20))):
        frame = observe()
        decision = _decide(goal, frame, steps, cfg, transport)
        action = decision.get("action") or decision
        if decision.get("done") or action == "done":
            steps.append({"step": index, "decision": decision, "done": True})
            break
        tool = decision.get("tool") or "computer"
        if tool not in ACT_TOOLS:
            raise ActError(f"vision endpoint chose a tool act may not run: {tool!r}")
        arguments = decision.get("arguments") or {
            key: value for key, value in decision.items() if key not in {"tool", "done", "reason"}
        }
        if "action" not in arguments and isinstance(action, str) and action != "done":
            arguments["action"] = action
        arguments.setdefault("screenshot", False)
        result = execute(tool, arguments)
        steps.append(
            {
                "step": index,
                "decision": decision,
                "result": _short_result(result),
            }
        )
        if result.get("isError"):
            break
    return {"goal": goal, "steps": steps, "model": cfg["model"], "endpoint": bool(cfg["url"])}


def _decide(goal: str, frame: dict, steps: list, cfg: dict, transport) -> dict:
    image = _frame_image(frame)
    payload = {
        "model": cfg["model"],
        "messages": [
            {
                "role": "system",
                "content": (
                    "You drive a 1280x800 sandbox desktop. Reply with JSON only: "
                    '{"done": false, "tool": "computer", "arguments": {"action": "left_click", '
                    '"coordinate": [x, y]}} or {"done": true, "reason": "..."}.'
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"Goal: {goal}\nPrevious: {json.dumps(steps)[:2000]}"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}},
                ],
            },
        ],
        "temperature": 0,
    }
    if transport is not None:
        raw = transport(payload, cfg)
    else:
        raw = _post(cfg, payload)
    return _parse_decision(raw)


def _post(cfg: dict, payload: dict) -> dict:
    url = cfg["url"]
    if not url.endswith("/chat/completions"):
        url = url + "/chat/completions"
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if cfg["key"]:
        headers["Authorization"] = f"Bearer {cfg['key']}"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise ActError(f"vision endpoint failed: {exc}") from exc


def _parse_decision(raw: dict) -> dict:
    if "done" in raw or "arguments" in raw or "action" in raw:
        return raw
    try:
        text = raw["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ActError("vision endpoint returned no decision") from exc
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.split("\n", 1)[-1]
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise ActError(f"vision decision was not JSON: {text[:200]}") from exc
    if not isinstance(parsed, dict):
        raise ActError("vision decision must be an object")
    return parsed


def _frame_image(frame: dict) -> str:
    for item in frame.get("content") or []:
        if item.get("type") == "image":
            return item.get("data") or ""
    return ""


def _short_result(result: dict) -> dict[str, Any]:
    texts = [
        item.get("text")
        for item in result.get("content") or []
        if item.get("type") == "text"
    ]
    return {"isError": bool(result.get("isError")), "text": " ".join(t for t in texts if t)}
