"""Per-bot identity: sanitised name, optional raster avatar, disk cache."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

MAX_NAME_CHARS = 24
MAX_AVATAR_BYTES = 256 * 1024
AVATAR_SIZE = 64
MAX_AVATAR_EDGE = 4096
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
WEBP_RIFF = b"RIFF"
WEBP_TAG = b"WEBP"
SVG_MARKERS = (b"<svg", b"<?xml", b"<!doctype svg")

_LOCK = threading.Lock()


class IdentityError(ValueError):
    """Raised when a name, slug, or avatar fails validation."""


@dataclass(frozen=True)
class Identity:
    name: str
    slug: str
    avatar_png: bytes | None = None

    @property
    def has_avatar(self) -> bool:
        return bool(self.avatar_png)

    def public_dict(self, *, include_avatar: bool = False) -> dict:
        payload = {
            "name": self.name,
            "slug": self.slug,
            "has_avatar": self.has_avatar,
        }
        if include_avatar and self.avatar_png:
            payload["avatar_png_base64"] = base64.b64encode(self.avatar_png).decode("ascii")
        return payload


def data_home(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    return Path(env.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def store_root(environ: dict[str, str] | None = None) -> Path:
    return data_home(environ) / "agentdesk-remote"


def identities_dir(environ: dict[str, str] | None = None) -> Path:
    return store_root(environ) / "identities"


def current_path(environ: dict[str, str] | None = None) -> Path:
    return store_root(environ) / "identity.json"


def sanitise_name(raw: object) -> str:
    if raw is None:
        raise IdentityError("name is required")
    if not isinstance(raw, str):
        raise IdentityError("name must be a string")
    cleaned = []
    for char in raw:
        category = unicodedata.category(char)
        if category.startswith("C"):
            continue
        cleaned.append(char)
    name = " ".join("".join(cleaned).split())
    if not name:
        raise IdentityError("name is empty after sanitising")
    if len(name) > MAX_NAME_CHARS:
        name = name[:MAX_NAME_CHARS].rstrip()
    if not name:
        raise IdentityError("name is empty after sanitising")
    return name


def slug_for(name: str) -> str:
    folded = unicodedata.normalize("NFKD", name)
    ascii_name = folded.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    if not slug:
        slug = "bot-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
    slug = slug[:48].strip("-")
    if not slug or not SLUG_RE.fullmatch(slug):
        raise IdentityError("could not build a safe slug")
    return slug


def safe_identity_dir(slug: str, environ: dict[str, str] | None = None) -> Path:
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise IdentityError("invalid identity slug")
    if slug in {".", ".."} or "/" in slug or "\\" in slug:
        raise IdentityError("invalid identity slug")
    root = identities_dir(environ).resolve()
    path = (root / slug).resolve()
    if path != root and root not in path.parents:
        raise IdentityError("invalid identity slug")
    if path.parent != root:
        raise IdentityError("invalid identity slug")
    return path


def detect_raster_kind(data: bytes) -> str:
    if not data:
        raise IdentityError("avatar is empty")
    head = data[:256].lstrip().lower()
    if any(marker in head for marker in SVG_MARKERS) or head.startswith(b"<"):
        raise IdentityError("avatar must be a raster image; SVG is not accepted")
    if data.startswith(PNG_MAGIC):
        return "png"
    if data.startswith(JPEG_MAGIC):
        return "jpeg"
    if len(data) >= 12 and data[:4] == WEBP_RIFF and data[8:12] == WEBP_TAG:
        return "webp"
    raise IdentityError("avatar must be PNG, JPEG, or WebP")


def decode_avatar_base64(raw: object) -> bytes:
    if not isinstance(raw, str) or not raw.strip():
        raise IdentityError("avatar_base64 must be a non-empty string")
    text = raw.strip()
    if text.lower().startswith("data:"):
        comma = text.find(",")
        if comma < 0:
            raise IdentityError("avatar data URI is missing a payload")
        header = text[:comma].lower()
        if "svg" in header:
            raise IdentityError("avatar must be a raster image; SVG is not accepted")
        text = text[comma + 1 :]
    try:
        data = base64.b64decode(text, validate=False)
    except (ValueError, TypeError) as exc:
        raise IdentityError("avatar_base64 is not valid base64") from exc
    if len(data) > MAX_AVATAR_BYTES:
        raise IdentityError(f"avatar exceeds {MAX_AVATAR_BYTES} bytes")
    detect_raster_kind(data)
    return data


def process_avatar(data: bytes) -> bytes:
    if len(data) > MAX_AVATAR_BYTES:
        raise IdentityError(f"avatar exceeds {MAX_AVATAR_BYTES} bytes")
    detect_raster_kind(data)
    png = _resize_circle_png(data)
    if len(png) > MAX_AVATAR_BYTES:
        raise IdentityError("processed avatar is too large")
    if not png.startswith(PNG_MAGIC):
        raise IdentityError("avatar processing did not produce a PNG")
    return png


def load_avatar_file(path: str | Path) -> bytes:
    file_path = Path(path)
    if not file_path.is_file():
        raise IdentityError(f"avatar file not found: {file_path}")
    size = file_path.stat().st_size
    if size > MAX_AVATAR_BYTES:
        raise IdentityError(f"avatar exceeds {MAX_AVATAR_BYTES} bytes")
    data = file_path.read_bytes()
    return process_avatar(data)


def load_current(environ: dict[str, str] | None = None) -> Identity | None:
    path = current_path(environ)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not payload.get("slug"):
        return None
    try:
        return load_slug(str(payload["slug"]), environ)
    except IdentityError:
        return None


def load_slug(slug: str, environ: dict[str, str] | None = None) -> Identity:
    folder = safe_identity_dir(slug, environ)
    meta_path = folder / "identity.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise IdentityError(f"identity {slug} is missing") from exc
    name = sanitise_name(meta.get("name"))
    stored_slug = str(meta.get("slug") or slug)
    if stored_slug != slug:
        raise IdentityError("stored slug does not match directory")
    avatar = None
    avatar_path = folder / "avatar.png"
    if avatar_path.is_file():
        avatar = avatar_path.read_bytes()
        if not avatar.startswith(PNG_MAGIC):
            avatar = None
    return Identity(name=name, slug=slug, avatar_png=avatar)


def save_identity(
    name: str,
    avatar_png: bytes | None = None,
    *,
    keep_avatar: bool = False,
    environ: dict[str, str] | None = None,
) -> Identity:
    clean = sanitise_name(name)
    slug = slug_for(clean)
    folder = safe_identity_dir(slug, environ)
    with _LOCK:
        folder.mkdir(parents=True, exist_ok=True)
        existing_avatar = None
        avatar_path = folder / "avatar.png"
        if keep_avatar and avatar_path.is_file():
            existing_avatar = avatar_path.read_bytes()
        png = avatar_png if avatar_png is not None else existing_avatar
        if png is not None:
            if not png.startswith(PNG_MAGIC):
                raise IdentityError("cached avatar must be PNG")
            _write_bytes(avatar_path, png, 0o600)
        elif avatar_path.exists() and not keep_avatar:
            avatar_path.unlink()
        identity = Identity(name=clean, slug=slug, avatar_png=png)
        meta = {"name": identity.name, "slug": identity.slug, "has_avatar": identity.has_avatar}
        _write_text(folder / "identity.json", json.dumps(meta, indent=2) + "\n", 0o600)
        _write_text(
            current_path(environ),
            json.dumps({"slug": slug, "name": clean}, indent=2) + "\n",
            0o600,
        )
        _cache_stamp(folder, identity)
        return identity


def set_current_from_name(
    name: str,
    *,
    environ: dict[str, str] | None = None,
) -> Identity:
    clean = sanitise_name(name)
    slug = slug_for(clean)
    folder = safe_identity_dir(slug, environ)
    if (folder / "identity.json").is_file():
        identity = load_slug(slug, environ)
        if identity.name != clean:
            identity = save_identity(clean, identity.avatar_png, environ=environ)
        else:
            _write_text(
                current_path(environ),
                json.dumps({"slug": slug, "name": identity.name}, indent=2) + "\n",
                0o600,
            )
        return identity
    return save_identity(clean, None, environ=environ)


def set_avatar(
    avatar_png: bytes,
    *,
    environ: dict[str, str] | None = None,
) -> Identity:
    current = load_current(environ)
    if current is None:
        raise IdentityError("set a name before setting an avatar")
    return save_identity(current.name, avatar_png, environ=environ)


def clear_current(environ: dict[str, str] | None = None) -> None:
    with _LOCK:
        path = current_path(environ)
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def fingerprint(identity: Identity | None) -> str:
    if identity is None:
        return "none"
    digest = hashlib.sha1()
    digest.update(b"v1|")
    digest.update(identity.slug.encode("utf-8"))
    digest.update(b"|")
    digest.update(identity.name.encode("utf-8"))
    digest.update(b"|")
    if identity.avatar_png:
        digest.update(identity.avatar_png)
    return digest.hexdigest()[:16]


def format_action(identity: Identity | None, tool: str, args: dict) -> str:
    action = str(args.get("action") or "").strip()
    coord = args.get("coordinate")
    if tool == "computer" and action in {"left_click", "click", "right_click", "double_click"}:
        verb = "click" if action in {"left_click", "click"} else action.replace("_", " ")
        if isinstance(coord, (list, tuple)) and len(coord) >= 2:
            text = f"{verb} {int(coord[0])},{int(coord[1])}"
        else:
            text = verb
    elif tool == "computer" and action:
        text = action.replace("_", " ")
        if isinstance(coord, (list, tuple)) and len(coord) >= 2:
            text = f"{text} {int(coord[0])},{int(coord[1])}"
    else:
        text = f"{tool} {action}".strip()
    if identity and identity.name:
        return f"{identity.name}: {text}"
    return text


def _cache_stamp(folder: Path, identity: Identity) -> None:
    stamp = folder / ".fingerprint"
    _write_text(stamp, fingerprint(identity) + "\n", 0o600)


def _write_text(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(mode)
    tmp.replace(path)


def _write_bytes(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.chmod(mode)
    tmp.replace(path)


def _resize_circle_png(data: bytes) -> bytes:
    pillow = _pillow_circle(data)
    if pillow is not None:
        return pillow
    converted = _cli_circle(data)
    if converted is not None:
        return converted
    if data.startswith(PNG_MAGIC):
        return data
    raise IdentityError("Pillow, ImageMagick, or ffmpeg is needed to process this avatar")


def _pillow_circle(data: bytes) -> bytes | None:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        if image.width > MAX_AVATAR_EDGE or image.height > MAX_AVATAR_EDGE:
            raise IdentityError("avatar dimensions are too large")
        image = image.convert("RGBA")
        side = min(image.width, image.height)
        left = (image.width - side) // 2
        top = (image.height - side) // 2
        image = image.crop((left, top, left + side, top + side))
        image = image.resize((AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS)
        mask = Image.new("L", (AVATAR_SIZE, AVATAR_SIZE), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, AVATAR_SIZE - 1, AVATAR_SIZE - 1), fill=255)
        image.putalpha(mask)
        out = io.BytesIO()
        image.save(out, format="PNG", optimize=True)
        return out.getvalue()


def _cli_circle(data: bytes) -> bytes | None:
    magick = shutil.which("magick") or shutil.which("convert")
    if magick:
        cmd = [
            magick,
            "-",
            "-resize",
            f"{AVATAR_SIZE}x{AVATAR_SIZE}^",
            "-gravity",
            "center",
            "-extent",
            f"{AVATAR_SIZE}x{AVATAR_SIZE}",
            "png:-",
        ]
        result = subprocess.run(cmd, input=data, capture_output=True, timeout=8, check=False)
        if result.returncode == 0 and result.stdout.startswith(PNG_MAGIC):
            return result.stdout
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        with tempfile.NamedTemporaryFile(suffix=".img", delete=False) as handle:
            handle.write(data)
            src = handle.name
        try:
            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                src,
                "-vf",
                f"scale={AVATAR_SIZE}:{AVATAR_SIZE}:force_original_aspect_ratio=increase,"
                f"crop={AVATAR_SIZE}:{AVATAR_SIZE}",
                "-f",
                "image2",
                "pipe:1",
            ]
            result = subprocess.run(cmd, capture_output=True, timeout=8, check=False)
        finally:
            os.unlink(src)
        if result.returncode == 0 and result.stdout.startswith(PNG_MAGIC):
            return result.stdout
    return None
