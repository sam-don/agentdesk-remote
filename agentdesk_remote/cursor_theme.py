"""Identity cursor: SVG name tag, XCursor theme, live nested Hyprland switch.

Upstream agentdesk builds one global AgentDesk theme and sets XCURSOR_THEME
when the nested compositor starts, so a label change needs a restart. This
module writes a per-identity theme into paths already on that compositor's
XCURSOR_PATH and asks only the nested instance to reload the cursor.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

from .identity import Identity, data_home, fingerprint, store_root
from .wayland import list_instances, nested_signatures, runtime_dir

THEME_PREFIX = "AgentDesk-id-"
UPSTREAM_THEME = "AgentDesk"
DEFAULT_ACCENT = "#0a0a0a"  # Grok Bot monochrome: near-black fill, white outline and text
DEFAULT_SIZE = 32
NOMINAL_SIZES = (24, 32, 48, 64)
HOT_X, HOT_Y = 5.5, 3.2
SHAPE_NAMES = """
left_ptr arrow top_left_arrow pointer hand hand1 hand2 pointing_hand text xterm ibeam
crosshair cross tcross wait watch progress left_ptr_watch half-busy grab openhand
grabbing closedhand dnd-move move fleur size_all all-scroll not-allowed crossed_circle
forbidden no-drop help question_arrow whats_this context-menu cell plus col-resize
sb_h_double_arrow split_h row-resize sb_v_double_arrow split_v e-resize right_side
w-resize left_side n-resize top_side s-resize bottom_side ne-resize top_right_corner
nw-resize top_left_corner se-resize bottom_right_corner sw-resize bottom_left_corner
ew-resize h_double_arrow size_hor ns-resize v_double_arrow size_ver nesw-resize
fd_double_arrow size_bdiag nwse-resize bd_double_arrow size_fdiag zoom-in zoom-out
copy dnd-copy alias dnd-link vertical-text dnd-none dnd-ask
""".split()

_UPSTREAM = None
_LAST_APPLY: dict[str, str] = {}


def theme_name_for(identity: Identity) -> str:
    return THEME_PREFIX + identity.slug


def svg(accent: str, identity: Identity) -> str:
    """Arrow plus a pill. Avatar is a circular PNG embedded as a data URI."""
    label = identity.name.strip()
    safe = label.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    avatar = identity.avatar_png
    avatar_slot = 13.0 if avatar else 0.0
    text_width = 5.9 * len(label)
    pill_width = text_width + 14 + avatar_slot if label else 0
    width = max(22, 15 + pill_width + 3)
    height = 40 if label else 28
    pill = ""
    if label:
        text_x = 22 + avatar_slot
        image = ""
        if avatar:
            href = "data:image/png;base64," + base64.b64encode(avatar).decode("ascii")
            image = f"""
    <clipPath id="avatarClip"><circle cx="23.2" cy="29.5" r="5.4"/></clipPath>
    <image href="{href}" x="17.8" y="24.1" width="10.8" height="10.8"
           clip-path="url(#avatarClip)" preserveAspectRatio="xMidYMid slice"/>
    <circle cx="23.2" cy="29.5" r="5.4" fill="none" stroke="#ffffff" stroke-width="0.8"/>"""
        pill = f"""
  <g filter="url(#shadow)">
    <rect x="15" y="22" width="{pill_width:.1f}" height="15" rx="7.5"
          fill="{accent}" stroke="#ffffff" stroke-width="1.4"/>{image}
    <text x="{text_x:.1f}" y="32.6" font-family="Inter, 'Noto Sans', 'DejaVu Sans', sans-serif"
          font-size="10" font-weight="700" fill="#ffffff"
          textLength="{text_width:.1f}" lengthAdjust="spacingAndGlyphs">{safe}</text>
  </g>"""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width:.1f}" height="{height}"
     viewBox="0 0 {width:.1f} {height}">
  <defs>
    <filter id="shadow" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur in="SourceAlpha" stdDeviation="0.9"/>
      <feOffset dy="1" result="blur"/>
      <feComponentTransfer><feFuncA type="linear" slope="0.4"/></feComponentTransfer>
      <feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
  <path filter="url(#shadow)" d="M{HOT_X} {HOT_Y} L5.5 24.5 L10.8 19.4 L18.8 19.4 Z"
        fill="{accent}" stroke="#ffffff" stroke-width="2" stroke-linejoin="round"/>{pill}
</svg>
"""


def sandbox_icons_dir(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    override = env.get("AGENTDESK_REMOTE_ICONS_DIR")
    if override:
        return Path(override)
    return data_home(env) / "agentdesk" / "icons"


def icon_search_dirs(environ: dict[str, str] | None = None) -> list[Path]:
    env = os.environ if environ is None else environ
    dirs = [sandbox_icons_dir(env), data_home(env) / "icons"]
    extra = env.get("AGENTDESK_REMOTE_ICONS_DIR")
    if extra:
        dirs = [Path(extra)]
    seen: list[Path] = []
    for path in dirs:
        if path not in seen:
            seen.append(path)
    return seen


def cursor_size(environ: dict[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    raw = env.get("AGENTDESK_CURSOR_SIZE") or env.get("XCURSOR_SIZE")
    if raw:
        try:
            size = int(raw)
            if size in NOMINAL_SIZES:
                return size
        except ValueError:
            pass
    cfg = _agentdesk_config(env)
    size = cfg.get("cursor_size", DEFAULT_SIZE)
    try:
        size = int(size)
    except (TypeError, ValueError):
        return DEFAULT_SIZE
    return size if size in NOMINAL_SIZES else DEFAULT_SIZE


def cursor_accent(environ: dict[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    cfg = _agentdesk_config(env)
    accent = str(cfg.get("accent") or DEFAULT_ACCENT)
    if not accent.startswith("#"):
        accent = "#" + accent
    return accent


def nested_instance_signature(
    runtime: Path | None = None,
    environ: dict[str, str] | None = None,
) -> str | None:
    """Return the agentdesk nested Hyprland signature, never the host session."""
    env = os.environ if environ is None else environ
    root = runtime or _runtime_from_env(env)
    known = nested_signatures(root)
    live = [
        item
        for item in list_instances(root)
        if item["alive"] and item["nested"] and item["signature"]
    ]
    for item in live:
        if item["signature"] in known:
            return str(item["signature"])
    state_path = root / "agentdesk" / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    signature = str(state.get("instance") or "")
    if signature:
        for item in live:
            if item["signature"] == signature:
                return signature
        # state.json is written by agentdesk for the nested compositor.
        if signature in known or not live:
            return signature
    if len(live) == 1:
        return str(live[0]["signature"])
    return None


def host_instance_signature(
    runtime: Path | None = None,
    environ: dict[str, str] | None = None,
) -> str | None:
    env = os.environ if environ is None else environ
    root = runtime or _runtime_from_env(env)
    hosts = [
        item
        for item in list_instances(root)
        if item["alive"] and not item["nested"] and item["signature"]
    ]
    current = env.get("HYPRLAND_INSTANCE_SIGNATURE")
    if current:
        for item in hosts:
            if item["signature"] == current:
                return current
    if hosts:
        hosts.sort(key=lambda item: item["pid"])
        return str(hosts[0]["signature"])
    return current or None


def ensure_identity_theme(
    identity: Identity,
    *,
    environ: dict[str, str] | None = None,
    accent: str | None = None,
) -> Path | None:
    env = os.environ if environ is None else environ
    # The identity cursor uses the fixed monochrome palette, not upstream's accent.
    accent = DEFAULT_ACCENT
    name = theme_name_for(identity)
    wanted = _theme_fingerprint(identity, accent)
    written = None
    svg_text = svg(accent, identity)
    data = None
    for icons in icon_search_dirs(env):
        theme = icons / name
        stamp = theme / "cursors" / ".fingerprint"
        if stamp.exists() and stamp.read_text(encoding="utf-8").strip() == wanted:
            written = theme
            continue
        if data is None:
            data = _build_xcursor(svg_text)
            if data is None:
                return written
        _write_theme(theme, name, data, wanted)
        written = theme
    cache = store_root(env) / "identities" / identity.slug / "cursor"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "cursor.svg").write_text(svg_text, encoding="utf-8")
    (cache / ".fingerprint").write_text(wanted + "\n", encoding="utf-8")
    return written


def apply_identity_cursor(
    identity: Identity | None,
    *,
    environ: dict[str, str] | None = None,
    runtime: Path | None = None,
    force: bool = False,
) -> dict:
    """Apply or restore the nested compositor cursor. Never talks to the host."""
    env = dict(os.environ if environ is None else environ)
    signature = nested_instance_signature(runtime, env)
    host = host_instance_signature(runtime, env)
    result = {
        "applied": False,
        "live": False,
        "theme": UPSTREAM_THEME if identity is None else theme_name_for(identity),
        "instance": signature,
        "reason": "",
    }
    if not signature:
        result["reason"] = "nested sandbox is not running"
        return result
    if host and signature == host:
        result["reason"] = "refusing to change the host session cursor"
        result["instance"] = None
        return result
    key = f"{signature}|{fingerprint(identity)}|{cursor_size(env)}"
    if not force and _LAST_APPLY.get("key") == key:
        result["applied"] = True
        result["live"] = True
        result["reason"] = "already applied"
        return result
    if identity is not None:
        theme_dir = ensure_identity_theme(identity, environ=env)
        if theme_dir is None:
            result["reason"] = "rsvg-convert is needed to draw the identity cursor"
            return result
        theme = theme_name_for(identity)
    else:
        theme = UPSTREAM_THEME
    size = cursor_size(env)
    ok, detail = _setcursor_nested(signature, theme, size, env)
    result["applied"] = ok
    result["live"] = ok
    result["reason"] = detail
    result["theme"] = theme
    if ok:
        _LAST_APPLY["key"] = key
    return result


def preview_svg(identity: Identity, out_path: str | Path, accent: str | None = None) -> None:
    Path(out_path).write_text(svg(accent or DEFAULT_ACCENT, identity), encoding="utf-8")


def _theme_fingerprint(identity: Identity, accent: str) -> str:
    digest = hashlib.sha1()
    digest.update(b"cursor-v2|")
    digest.update(accent.lower().encode("ascii", "ignore"))
    digest.update(b"|")
    digest.update(fingerprint(identity).encode("ascii"))
    return digest.hexdigest()[:12]


def _write_theme(theme: Path, name: str, data: bytes, wanted: str) -> None:
    cursors = theme / "cursors"
    if cursors.exists():
        shutil.rmtree(cursors)
    cursors.mkdir(parents=True)
    (cursors / "default").write_bytes(data)
    for shape in _shape_names():
        target = cursors / shape
        if not target.exists():
            target.symlink_to("default")
    (theme / "index.theme").write_text(
        f"[Icon Theme]\nName={name}\nComment=agentdesk-remote identity cursor\n",
        encoding="utf-8",
    )
    (cursors / ".fingerprint").write_text(wanted + "\n", encoding="utf-8")


def _build_xcursor(svg_text: str) -> bytes | None:
    upstream = _upstream_cursor()
    render = upstream.render_png if upstream is not None else _render_png
    decode = upstream.decode_png if upstream is not None else _decode_png
    pack = upstream.xcursor if upstream is not None else _xcursor
    if not shutil.which("rsvg-convert"):
        return None
    images = []
    with tempfile.TemporaryDirectory() as tmp:
        for nominal in _nominal_sizes():
            scale = nominal / 32
            png = Path(tmp) / f"{nominal}.png"
            render(svg_text, scale, png)
            width, height, rgba = decode(png.read_bytes())
            hot_x = min(width - 1, math.floor(HOT_X * scale))
            hot_y = min(height - 1, math.floor(HOT_Y * scale))
            images.append((nominal, width, height, hot_x, hot_y, rgba))
    return pack(images)


def _setcursor_nested(
    signature: str,
    theme: str,
    size: int,
    environ: dict[str, str],
) -> tuple[bool, str]:
    hyprctl = shutil.which("hyprctl")
    if not hyprctl:
        return False, "hyprctl is not installed"
    env = dict(environ)
    # Talk to the nested compositor by signature. Do not inherit a host-only
    # cursor change: --instance pins the target.
    cmd = [hyprctl, "--instance", signature, "setcursor", theme, str(size)]
    try:
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        return False, out or f"hyprctl setcursor exited {proc.returncode}"
    lowered = out.lower()
    if "fail" in lowered or "error" in lowered or "not found" in lowered:
        return False, out
    return True, out or "ok"


def _upstream_cursor():
    global _UPSTREAM
    if _UPSTREAM is not None:
        return _UPSTREAM or None
    for path in _upstream_roots():
        cursor_py = path / "agentdesk" / "cursor.py"
        if not cursor_py.is_file():
            continue
        sys.path.insert(0, str(path))
        try:
            from agentdesk import cursor as upstream  # type: ignore
        except ImportError:
            continue
        _UPSTREAM = upstream
        return upstream
    try:
        from agentdesk import cursor as upstream  # type: ignore
    except ImportError:
        _UPSTREAM = False
        return None
    _UPSTREAM = upstream
    return upstream


def _upstream_roots() -> list[Path]:
    home = Path.home()
    return [
        home / ".local/share/omarchy-computer-use",
        home / ".config/omarchy/plugins/io.github.enricofranke.omarchy-computer-use",
        home / ".local/share/omarchy/plugins/io.github.enricofranke.omarchy-computer-use",
    ]


def _shape_names() -> list[str]:
    upstream = _upstream_cursor()
    if upstream is not None:
        return list(upstream.SHAPE_NAMES)
    return list(SHAPE_NAMES)


def _nominal_sizes() -> tuple[int, ...]:
    upstream = _upstream_cursor()
    if upstream is not None:
        return tuple(upstream.NOMINAL_SIZES)
    return NOMINAL_SIZES


def _agentdesk_config(environ: dict[str, str]) -> dict:
    config_home = Path(environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = config_home / "agentdesk" / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _runtime_from_env(environ: dict[str, str]) -> Path:
    if environ.get("XDG_RUNTIME_DIR"):
        return Path(environ["XDG_RUNTIME_DIR"])
    return runtime_dir()


def _render_png(svg_text, scale, out_path):
    rsvg = shutil.which("rsvg-convert")
    if not rsvg:
        raise RuntimeError("rsvg-convert (librsvg) is needed to draw a custom cursor")
    with tempfile.NamedTemporaryFile("w", suffix=".svg", delete=False) as handle:
        handle.write(svg_text)
        svg_path = handle.name
    try:
        subprocess.run([rsvg, "-z", str(scale), "-o", str(out_path), svg_path], check=True)
    finally:
        os.unlink(svg_path)


def _decode_png(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, width, height = 8, b"", 0, 0
    while pos < len(data):
        (length,) = struct.unpack_from(">I", data, pos)
        kind = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or colour != 6 or interlace:
                raise ValueError("expected 8-bit RGBA non-interlaced PNG")
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    raw = zlib.decompress(idat)
    stride = width * 4
    rows, prev = [], bytearray(stride)
    for _y in range(height):
        start = _y * (stride + 1)
        kind = raw[start]
        row = bytearray(raw[start + 1 : start + 1 + stride])
        for i in range(stride):
            a = row[i - 4] if i >= 4 else 0
            b = prev[i]
            c = prev[i - 4] if i >= 4 else 0
            if kind == 1:
                row[i] = (row[i] + a) & 0xFF
            elif kind == 2:
                row[i] = (row[i] + b) & 0xFF
            elif kind == 3:
                row[i] = (row[i] + (a + b) // 2) & 0xFF
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                row[i] = (row[i] + pred) & 0xFF
        rows.append(row)
        prev = row
    return width, height, b"".join(rows)


def _xcursor(images):
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, len(images))
    toc, chunks = b"", b""
    offset = 16 + 12 * len(images)
    for nominal, width, height, xhot, yhot, rgba in images:
        pixels = bytearray(width * height * 4)
        for i in range(width * height):
            r, g, b, a = rgba[i * 4 : i * 4 + 4]
            pixels[i * 4 : i * 4 + 4] = bytes((b * a // 255, g * a // 255, r * a // 255, a))
        chunk = struct.pack("<IIIIIIIII", 36, 0xFFFD0002, nominal, 1, width, height, xhot, yhot, 0)
        chunk += bytes(pixels)
        toc += struct.pack("<III", 0xFFFD0002, nominal, offset)
        chunks += chunk
        offset += len(chunk)
    return header + toc + chunks
