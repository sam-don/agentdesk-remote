from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from agentdesk_remote.bridge import Bridge
from agentdesk_remote.child import StdioChild
from agentdesk_remote.config import Settings
from agentdesk_remote.cursor_theme import (
    apply_identity_cursor,
    nested_instance_signature,
    svg,
    theme_name_for,
)
from agentdesk_remote.http import McpHttpServer
from agentdesk_remote.identity import (
    Identity,
    IdentityError,
    decode_avatar_base64,
    detect_raster_kind,
    format_action,
    load_current,
    process_avatar,
    safe_identity_dir,
    sanitise_name,
    save_identity,
    slug_for,
)
from agentdesk_remote.identity_ops import IDENTITY_TOOL, set_identity
from agentdesk_remote.runtime import Runtime
from tests.pngutil import make_png

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "tests" / "fake_stdio_server.py"
TOKEN = "identity-token"


@pytest.fixture
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("AGENTDESK_REMOTE_ICONS_DIR", str(tmp_path / "icons"))
    return tmp_path


def test_sanitise_name_strips_controls_and_caps_length():
    assert sanitise_name("  The   Don  ") == "The Don"
    assert sanitise_name("HaloBox\n") == "HaloBox"
    long_name = "A" * 40
    assert sanitise_name(long_name) == "A" * 24
    with pytest.raises(IdentityError):
        sanitise_name("\n\t")
    with pytest.raises(IdentityError):
        sanitise_name(12)


def test_slug_safety_rejects_path_traversal(data_home: Path):
    assert slug_for("The Don") == "the-don"
    assert slug_for("HaloBox") == "halobox"
    with pytest.raises(IdentityError):
        safe_identity_dir("../etc", {"XDG_DATA_HOME": str(data_home)})
    with pytest.raises(IdentityError):
        safe_identity_dir("foo/bar", {"XDG_DATA_HOME": str(data_home)})
    with pytest.raises(IdentityError):
        safe_identity_dir("..", {"XDG_DATA_HOME": str(data_home)})
    folder = safe_identity_dir("the-don", {"XDG_DATA_HOME": str(data_home)})
    assert folder.name == "the-don"
    assert ".." not in folder.parts


def test_avatar_magic_bytes_reject_svg_and_oversize():
    png = make_png()
    assert detect_raster_kind(png) == "png"
    with pytest.raises(IdentityError, match="SVG"):
        detect_raster_kind(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")
    with pytest.raises(IdentityError, match="SVG"):
        decode_avatar_base64("data:image/svg+xml;base64,PHN2Zz4=")
    huge = png + b"\x00" * (256 * 1024)
    with pytest.raises(IdentityError, match="262144"):
        process_avatar(huge)
    with pytest.raises(IdentityError):
        detect_raster_kind(b"GIF89a" + b"\x00" * 20)


def test_svg_contains_only_avatar_pin(data_home: Path):
    png = process_avatar(make_png(16, 16, (200, 40, 40)))
    identity = Identity(name="The Don", slug="the-don", avatar_png=png)
    markup = svg("#ff7a1a", identity)
    assert "The Don" not in markup
    assert "<text" not in markup
    assert "data:image/png;base64," in markup
    assert base64.b64encode(png).decode("ascii") in markup
    assert theme_name_for(identity) == "AgentDesk-id-the-don"
    escaped = svg("#ff7a1a", Identity(name="<", slug="bot"))
    assert "&lt;</text>" in escaped
    assert "><</text>" not in escaped


def test_identity_store_roundtrip(data_home: Path):
    png = process_avatar(make_png())
    saved = save_identity("The Don", png)
    loaded = load_current()
    assert loaded is not None
    assert loaded.name == "The Don"
    assert loaded.slug == "the-don"
    assert loaded.avatar_png == png
    folder = data_home / "agentdesk-remote" / "identities" / "the-don"
    assert (folder / "identity.json").is_file()
    assert (folder / "avatar.png").is_file()
    assert saved.has_avatar


def test_format_action_prefixes_bot_name():
    identity = Identity(name="The Don", slug="the-don")
    text = format_action(identity, "computer", {"action": "left_click", "coordinate": [600, 142]})
    assert text == "The Don: click 600,142"


def test_identity_tool_schema_and_mcp_roundtrip(data_home: Path):
    schema = IDENTITY_TOOL["inputSchema"]
    assert IDENTITY_TOOL["name"] == "identity"
    assert schema["properties"]["action"]["enum"] == ["set", "get", "clear"]
    assert "name" in schema["properties"]
    assert "avatar_base64" in schema["properties"]

    settings = Settings(token=TOKEN, command=[sys.executable, str(FAKE)])
    child = StdioChild(settings.command, os.environ.copy())
    child.start()
    child.initialize()
    bridge = Bridge(child, settings)
    runtime = Runtime(settings, bridge)
    try:
        listed = bridge.handle("tools/list", {})
        names = [tool["name"] for tool in listed["tools"]]
        assert "identity" in names
        tool = next(item for item in listed["tools"] if item["name"] == "identity")
        assert tool["inputSchema"]["properties"]["action"]["enum"] == ["set", "get", "clear"]

        png = make_png(12, 12, (10, 200, 80))
        result = bridge.handle(
            "tools/call",
            {
                "name": "identity",
                "arguments": {
                    "action": "set",
                    "name": "The Don",
                    "avatar_base64": base64.b64encode(png).decode("ascii"),
                },
            },
        )
        assert not result.get("isError")
        payload = json.loads(result["content"][0]["text"])
        assert payload["identity"]["name"] == "The Don"
        assert payload["identity"]["has_avatar"] is True

        shown = bridge.handle("tools/call", {"name": "identity", "arguments": {"action": "get"}})
        got = json.loads(shown["content"][0]["text"])
        assert got["name"] == "The Don"

        cleared = bridge.handle(
            "tools/call", {"name": "identity", "arguments": {"action": "clear"}}
        )
        assert json.loads(cleared["content"][0]["text"])["identity"]["name"] is None
    finally:
        runtime.stop()
        child.close()


def _rpc(
    url: str,
    payload: dict,
    token: str | None = TOKEN,
    session: str | None = None,
    extra=None,
):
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
    headers.update(extra or {})
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read()
            return response.status, dict(response.headers), json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        body = exc.read()
        parsed = json.loads(body) if body else None
        return exc.code, dict(exc.headers), parsed


def test_mcp_header_declares_identity_and_requires_auth(data_home: Path):
    settings = Settings(token=TOKEN, command=[sys.executable, str(FAKE)])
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
            extra={"X-Agent-Name": "The Don"},
        )
        assert status == 401
        assert load_current() is None

        status, headers, _ = _rpc(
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
            extra={"X-Agent-Name": "HaloBox"},
        )
        assert status == 200
        session = headers.get("Mcp-Session-Id") or headers.get("mcp-session-id")
        current = load_current()
        assert current is not None
        assert current.name == "HaloBox"

        status, _, listed = _rpc(
            url,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            session=session,
        )
        assert status == 200
        names = [tool["name"] for tool in listed["result"]["tools"]]
        assert "identity" in names
    finally:
        httpd.shutdown()
        httpd.server_close()
        runtime.stop()
        child.close()


def test_cli_identity_set_show_clear(data_home: Path, tmp_path: Path):
    avatar = tmp_path / "face.png"
    avatar.write_bytes(make_png(20, 20, (1, 2, 3)))
    env = os.environ.copy()
    env["XDG_DATA_HOME"] = str(data_home)
    env["AGENTDESK_REMOTE_ICONS_DIR"] = str(data_home / "icons")
    binary = ROOT / "bin" / "agentdesk-remote"
    set_result = subprocess.run(
        [
            sys.executable,
            str(binary),
            "identity",
            "set",
            "--name",
            "Realyze",
            "--avatar",
            str(avatar),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert set_result.returncode == 0, set_result.stderr
    shown = subprocess.run(
        [sys.executable, str(binary), "identity", "show"],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert shown.returncode == 0
    payload = json.loads(shown.stdout)
    assert payload["name"] == "Realyze"
    cleared = subprocess.run(
        [sys.executable, str(binary), "identity", "clear"],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert cleared.returncode == 0
    empty = subprocess.run(
        [sys.executable, str(binary), "identity", "show"],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert json.loads(empty.stdout)["name"] is None


def test_set_identity_helper_without_http(data_home: Path):
    result = set_identity(name="The Don")
    assert result["identity"]["slug"] == "the-don"


def _write_lock(root: Path, signature: str, pid: int, display: str) -> None:
    folder = root / "hypr" / signature
    folder.mkdir(parents=True)
    (folder / "hyprland.lock").write_text(f"{pid}\n{display}\n", encoding="utf-8")


def test_nested_signature_skips_host_session(tmp_path: Path):
    host_pid = os.getpid()
    _write_lock(tmp_path, "hostsig", host_pid, "wayland-1")
    _write_lock(tmp_path, "nestedsig", host_pid, "wayland-2")
    state = tmp_path / "agentdesk"
    state.mkdir()
    (state / "state.json").write_text('{"instance": "nestedsig"}', encoding="utf-8")
    assert nested_instance_signature(tmp_path, {"XDG_RUNTIME_DIR": str(tmp_path)}) == "nestedsig"


def test_apply_cursor_targets_nested_instance_only(
    data_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    host_pid = os.getpid()
    _write_lock(runtime, "hostsig", host_pid, "wayland-1")
    _write_lock(runtime, "nestedsig", host_pid, "wayland-2")
    state = runtime / "agentdesk"
    state.mkdir()
    (state / "state.json").write_text('{"instance": "nestedsig"}', encoding="utf-8")
    save_identity("The Don")
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        class Result:
            returncode = 0
            stdout = "ok"
            stderr = ""
        return Result()

    monkeypatch.setattr(
        "agentdesk_remote.cursor_theme.shutil.which", lambda name: "/usr/bin/hyprctl"
    )
    monkeypatch.setattr("agentdesk_remote.cursor_theme.subprocess.run", fake_run)
    monkeypatch.setattr(
        "agentdesk_remote.cursor_theme.ensure_identity_theme",
        lambda identity, environ=None, accent=None: data_home / "icons" / "AgentDesk-id-the-don",
    )
    identity = load_current()
    result = apply_identity_cursor(
        identity,
        environ={"XDG_RUNTIME_DIR": str(runtime), "XDG_DATA_HOME": str(data_home)},
        runtime=runtime,
        force=True,
    )
    assert result["instance"] == "nestedsig"
    assert calls
    assert calls[0][:3] == ["/usr/bin/hyprctl", "--instance", "nestedsig"]
    assert "hostsig" not in calls[0]
    assert calls[0][3] == "setcursor"
