"""Screenshot helpers: PNG inspection, JPEG conversion, optional grim capture."""

from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
from pathlib import Path

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8"


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != PNG_MAGIC:
        return None
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[:2] != JPEG_MAGIC:
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return int(width), int(height)
        if marker == 0xD8 or marker == 0xD9:
            i += 2
            continue
        if i + 3 >= len(data):
            break
        length = struct.unpack(">H", data[i + 2 : i + 4])[0]
        i += 2 + length
    return None


def image_size(data: bytes) -> tuple[int, int] | None:
    return png_size(data) or jpeg_size(data)


def convert_to_jpeg(data: bytes, quality: int = 75, scale: float = 1.0) -> tuple[bytes, str]:
    """Return (bytes, mime). Falls back to the original image if no encoder exists."""
    if data[:2] == JPEG_MAGIC and scale == 1.0:
        return data, "image/jpeg"
    converted = _pillow_convert(data, quality, scale)
    if converted is not None:
        return converted, "image/jpeg"
    converted = _cli_convert(data, quality, scale)
    if converted is not None:
        return converted, "image/jpeg"
    mime = "image/png" if data[:8] == PNG_MAGIC else "application/octet-stream"
    return data, mime


def grim_jpeg(
    wayland_display: str,
    quality: int = 75,
    scale: float = 1.0,
    cursor: bool = False,
    runtime_dir: str | None = None,
) -> bytes:
    if not shutil.which("grim"):
        raise RuntimeError("grim is not installed")
    cmd = ["grim", "-t", "jpeg", "-q", str(int(quality))]
    if cursor:
        cmd.append("-c")
    if scale and scale != 1.0:
        cmd += ["-s", f"{scale:g}"]
    cmd.append("-")
    env = dict(os.environ)
    env["WAYLAND_DISPLAY"] = wayland_display
    if runtime_dir:
        env["XDG_RUNTIME_DIR"] = runtime_dir
    result = subprocess.run(cmd, env=env, capture_output=True, timeout=4, check=False)
    if result.returncode != 0:
        err = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"grim jpeg failed: {err or result.returncode}")
    return result.stdout


def nested_wayland_display(runtime_dir: str | Path | None = None) -> str | None:
    base = Path(runtime_dir or os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    state_path = base / "agentdesk" / "state.json"
    try:
        import json

        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    socket = state.get("socket")
    return str(socket) if socket else None


def _pillow_convert(data: bytes, quality: int, scale: float) -> bytes | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    with Image.open(io.BytesIO(data)) as image:
        image = image.convert("RGB")
        if scale and scale != 1.0:
            width = max(1, int(round(image.width * scale)))
            height = max(1, int(round(image.height * scale)))
            image = image.resize((width, height), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=int(quality), optimize=True)
        return out.getvalue()


def _cli_convert(data: bytes, quality: int, scale: float) -> bytes | None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        vf = []
        if scale and scale != 1.0:
            vf.append(f"scale=iw*{scale:g}:ih*{scale:g}")
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "pipe:0"]
        if vf:
            cmd += ["-vf", ",".join(vf)]
        # ffmpeg qscale is inverse-ish; map JPEG quality 75 to about q 5.
        qscale = max(2, min(31, int(round((100 - quality) / 3) + 2)))
        cmd += ["-q:v", str(qscale), "-f", "image2", "pipe:1"]
        result = subprocess.run(cmd, input=data, capture_output=True, timeout=8, check=False)
        if result.returncode == 0 and result.stdout[:2] == JPEG_MAGIC:
            return result.stdout
    magick = shutil.which("magick") or shutil.which("convert")
    if magick:
        cmd = [magick, "-", "-quality", str(int(quality))]
        if scale and scale != 1.0:
            cmd += ["-resize", f"{scale * 100:g}%"]
        cmd.append("jpeg:-")
        result = subprocess.run(cmd, input=data, capture_output=True, timeout=8, check=False)
        if result.returncode == 0 and result.stdout[:2] == JPEG_MAGIC:
            return result.stdout
    return None
