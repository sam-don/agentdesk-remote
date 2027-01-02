from __future__ import annotations

import base64
import os
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from agentdesk_remote import cursor_theme as ct
from agentdesk_remote.identity import MAX_AVATAR_BYTES, load_current, process_avatar, save_identity
from tests.pngutil import make_png

NS = {"svg": "http://www.w3.org/2000/svg"}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict, Path, list]:
    runtime = tmp_path / "runtime"
    lock = runtime / "hypr" / "nestedsig"
    lock.mkdir(parents=True)
    (lock / "hyprland.lock").write_text(f"{os.getpid()}\nwayland-2\n")
    (runtime / "agentdesk").mkdir()
    (runtime / "agentdesk" / "state.json").write_text('{"instance": "nestedsig"}')
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(ct, "_build_xcursor", lambda markup: markup.encode())
    monkeypatch.setattr(ct, "_LAST_APPLY", {})

    def fake_set(signature, theme, size, environ):
        calls.append((signature, theme))
        return True, "ok"

    monkeypatch.setattr(ct, "_setcursor_nested", fake_set)
    values = {
        "XDG_RUNTIME_DIR": str(runtime),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "AGENTDESK_REMOTE_ICONS_DIR": str(tmp_path / "data" / "agentdesk" / "icons"),
    }
    return values, runtime, calls


def image_of(markup: str) -> str | None:
    root = ET.fromstring(markup)
    image = root.find(".//svg:image", NS)
    return None if image is None else image.attrib["href"]


def uri(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def stored(values: dict, theme: str) -> str:
    return (Path(values["AGENTDESK_REMOTE_ICONS_DIR"]) / theme / "cursors" / "default").read_text()


def test_default_avatar_applies_live_without_overriding_own_avatar(env):
    values, runtime, calls = env
    path = ct.default_avatar_path(values)
    halo = save_identity("HaloBox", environ=values)

    def apply(identity):
        result = ct.apply_identity_cursor(identity, environ=values, runtime=runtime)
        assert result["applied"]
        return stored(values, result["theme"])

    assert ">HB</text>" in apply(halo)
    raw = make_png(16, 16, (10, 20, 30))
    path.write_bytes(raw)
    default = process_avatar(raw)
    assert image_of(apply(halo)) == uri(default)
    assert image_of(apply(None)) == uri(default)
    assert load_current(values).avatar_png is None

    own = process_avatar(make_png(16, 16, (200, 40, 40)))
    don = save_identity("The Don", own, environ=values)
    assert image_of(apply(don)) == uri(own)

    other = make_png(16, 16, (90, 90, 90))
    path.write_bytes(other)
    before = len(calls)
    assert image_of(apply(None)) == uri(process_avatar(other))
    assert len(calls) == before + 2
    refresh, final = calls[-2:]
    assert refresh[0] == final[0] == "nestedsig"
    assert refresh[1] in {"AgentDesk-refresh-0", "AgentDesk-refresh-1"}
    assert final[1] == ct.FALLBACK_THEME
    assert stored(values, refresh[1]) == stored(values, ct.FALLBACK_THEME)
    apply(None)
    assert len(calls) == before + 2

    path.unlink()
    assert ">G</text>" in apply(None)
    assert ">HB</text>" in apply(halo)


@pytest.mark.parametrize(
    "content",
    [
        b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        b"GIF89a" + b"\x00" * 20,
        b"\x89PNG\r\n\x1a\n" + b"broken",
        make_png() + b"\x00" * MAX_AVATAR_BYTES,
        make_png(4097, 1, (1, 2, 3)),
    ],
)
def test_invalid_default_avatar_uses_initials(env, content):
    values, _, _ = env
    path = ct.default_avatar_path(values)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    assert ct.default_avatar(values) is None
    ct.ensure_fallback_theme(values)
    assert ">G</text>" in stored(values, ct.FALLBACK_THEME)


def test_default_avatar_rejects_symlink(env, tmp_path: Path):
    values, _, _ = env
    path = ct.default_avatar_path(values)
    path.parent.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "target.png"
    target.write_bytes(make_png())
    path.symlink_to(target)
    assert ct.default_avatar(values) is None


def test_sandbox_startup_theme_gets_current_pin(env):
    values, runtime, _ = env
    upstream = Path(values["AGENTDESK_REMOTE_ICONS_DIR"]) / ct.UPSTREAM_THEME / "cursors"
    upstream.mkdir(parents=True)
    (upstream / "default").write_text("upstream labelled cursor")
    (upstream / ".fingerprint").write_text("upstream-fingerprint")
    identity = save_identity("HaloBox", environ=values)

    ct.apply_identity_cursor(identity, environ=values, runtime=runtime)
    assert (upstream / "default").read_text() == stored(values, ct.theme_name_for(identity))
    assert (upstream / ".fingerprint").read_text() == "upstream-fingerprint"

    # Upstream rebuilds its own theme on a start after a config change.
    (upstream / "default").write_text("upstream labelled cursor")
    ct.apply_identity_cursor(identity, environ=values, runtime=runtime)
    assert "<rect" not in (upstream / "default").read_text()
    assert (upstream / "default").read_text() == stored(values, ct.theme_name_for(identity))

    ct.apply_identity_cursor(None, environ=values, runtime=runtime)
    assert (upstream / "default").read_text() == stored(values, ct.FALLBACK_THEME)
