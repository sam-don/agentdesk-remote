from __future__ import annotations

import base64
import os
import shutil
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from agentdesk_remote import cursor_theme as ct
from agentdesk_remote.identity import Identity, process_avatar, save_identity
from tests.pngutil import make_png

NS = {"svg": "http://www.w3.org/2000/svg"}


def unpack(data: bytes) -> list[tuple[int, int, int, int, int, bytes]]:
    count = struct.unpack_from("<I", data, 12)[0]
    images = []
    for i in range(count):
        _, nominal, offset = struct.unpack_from("<III", data, 16 + 12 * i)
        _, _, _, _, width, height, xhot, yhot, _ = struct.unpack_from(
            "<IIIIIIIII", data, offset
        )
        images.append((nominal, width, height, xhot, yhot, data[offset + 36 :]))
    return images


def test_pin_replaces_arrow_and_clips_avatar_to_circle():
    png = process_avatar(make_png(16, 16, (200, 40, 40)))
    root = ET.fromstring(ct.svg("#0a0a0a", Identity("The Don", "the-don", png)))
    image = root.find(".//svg:image", NS)
    assert image is not None
    assert image.attrib["clip-path"] == "url(#avatarClip)"
    assert image.attrib["href"] == "data:image/png;base64," + base64.b64encode(png).decode()
    clip = root.find(".//svg:clipPath/svg:circle", NS)
    assert clip is not None
    assert 22 <= ct.PIN_RADIUS * 2 <= 24
    texts = [t.text for t in root.findall(".//svg:text", NS)]
    assert texts == []
    pin = root.find(".//svg:path[@id='pin']", NS)
    assert pin is not None
    assert pin.attrib["fill"] == "#ffffff"


def test_no_avatar_and_fallback_show_initials():
    halo = ET.fromstring(ct.svg("#0a0a0a", Identity("HaloBox", "halobox")))
    assert [t.text for t in halo.findall(".//svg:text", NS)] == ["HB"]
    fallback = ET.fromstring(ct.fallback_svg())
    assert [t.text for t in fallback.findall(".//svg:text", NS)] == ["G"]
    assert fallback.find(".//svg:image", NS) is None
    assert ct.initials("The Don") == "TD"
    assert ct.initials("Realyze") == "R"
    assert ct.initials("!!!") == "!"
    escaped = ct.svg("#0a0a0a", Identity("<&>", "bot"))
    ET.fromstring(escaped)


def test_tip_and_hotspots_match_at_every_scale():
    markup = ct.fallback_svg()
    tip = ct.hotspot_from_svg(markup)
    assert tip == (ct.HOT_X, ct.HOT_Y)
    assert ct.PIN_CX - tip[0] == pytest.approx(ct.PIN_CY - tip[1])
    for nominal in ct.NOMINAL_SIZES:
        assert (tip[0] * nominal / 32).is_integer()
        assert (tip[1] * nominal / 32).is_integer()


@pytest.mark.skipif(not shutil.which("rsvg-convert"), reason="rsvg-convert not installed")
def test_rendered_xcursor_hotspot_is_on_the_tip():
    data = ct._build_xcursor(ct.fallback_svg())
    assert data is not None
    images = unpack(data)
    assert [image[0] for image in images] == list(ct.NOMINAL_SIZES)
    for nominal, width, _height, xhot, yhot, pixels in images:
        assert (xhot, yhot) == (int(ct.HOT_X * nominal / 32), int(ct.HOT_Y * nominal / 32))

        def alpha(x: int, y: int) -> int:
            return pixels[(y * width + x) * 4 + 3]

        assert alpha(xhot, yhot) > 0
        assert alpha(xhot + 1, yhot + 1) > alpha(xhot, yhot)
        assert alpha(xhot - 2, yhot - 2) < 32


def test_clear_identity_uses_pin_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    runtime = tmp_path / "runtime"
    lock = runtime / "hypr" / "nestedsig"
    lock.mkdir(parents=True)
    (lock / "hyprland.lock").write_text(f"{os.getpid()}\nwayland-2\n")
    (runtime / "agentdesk").mkdir()
    (runtime / "agentdesk" / "state.json").write_text('{"instance": "nestedsig"}')
    env = {"XDG_RUNTIME_DIR": str(runtime), "XDG_DATA_HOME": str(tmp_path / "data")}
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(ct, "_build_xcursor", lambda markup: markup.encode())

    def fake_set(signature, theme, size, environ):
        calls.append((signature, theme))
        return True, "ok"

    monkeypatch.setattr(ct, "_setcursor_nested", fake_set)
    identity = save_identity("The Don", environ=env)
    ct.apply_identity_cursor(identity, environ=env, runtime=runtime, force=True)
    result = ct.apply_identity_cursor(None, environ=env, runtime=runtime, force=True)
    assert result["theme"] == ct.FALLBACK_THEME
    assert calls == [
        ("nestedsig", "AgentDesk-refresh-0"),
        ("nestedsig", "AgentDesk-id-the-don"),
        ("nestedsig", "AgentDesk-refresh-1"),
        ("nestedsig", ct.FALLBACK_THEME),
    ]
    stored = tmp_path / "data" / "agentdesk" / "icons" / ct.FALLBACK_THEME / "cursors" / "default"
    assert stored.read_bytes() == ct.fallback_svg().encode()
    assert not (tmp_path / "data" / "agentdesk" / "icons" / ct.UPSTREAM_THEME).exists()
