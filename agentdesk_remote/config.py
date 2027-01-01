"""Runtime settings for the remote wrapper."""

from __future__ import annotations

import os
import shlex
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .auth import default_token_path, load_token
from .bind import DEFAULT_HOST, DEFAULT_PORT, parse_bind
from .coords import DEFAULT_HEIGHT, DEFAULT_WIDTH


def _truthy_path_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / ".local/bin/agentdesk",
        home / ".config/omarchy/plugins/io.github.enricofranke.omarchy-computer-use/bin/agentdesk",
        home / ".local/share/omarchy-computer-use/bin/agentdesk",
        home
        / ".local/share/omarchy/plugins"
        / "io.github.enricofranke.omarchy-computer-use/bin/agentdesk",
    ]


def find_agentdesk(environ: dict[str, str] | None = None) -> list[str]:
    env = os.environ if environ is None else environ
    override = env.get("AGENTDESK_REMOTE_COMMAND")
    if override:
        return shlex.split(override)
    explicit = env.get("AGENTDESK_BIN")
    if explicit:
        return [explicit, "mcp", "--role", env.get("AGENTDESK_REMOTE_ROLE", "operator")]
    which = shutil.which("agentdesk")
    if which:
        return [which, "mcp", "--role", env.get("AGENTDESK_REMOTE_ROLE", "operator")]
    for candidate in _truthy_path_candidates():
        if candidate.is_file():
            role = env.get("AGENTDESK_REMOTE_ROLE", "operator")
            return ["python3", str(candidate), "mcp", "--role", role]
    return ["agentdesk", "mcp", "--role", env.get("AGENTDESK_REMOTE_ROLE", "operator")]


@dataclass
class Settings:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    token: str = ""
    token_file: Path = field(default_factory=default_token_path)
    role: str = "operator"
    command: list[str] = field(default_factory=list)
    jpeg_quality: int = 75
    scale: float = 1.0
    screen_width: int = DEFAULT_WIDTH
    screen_height: int = DEFAULT_HEIGHT
    settle_ms: int = 150
    cursor_glide_ms: int = 0
    stop_on_exit: bool = False
    screenshot_format: str = "jpeg"

    def child_environment(self, base: dict[str, str] | None = None) -> dict[str, str]:
        env = dict(os.environ if base is None else base)
        env["AGENTDESK_ROLE"] = self.role
        env["AGENTDESK_STOP_ON_EXIT"] = "false" if not self.stop_on_exit else "true"
        env["AGENTDESK_CURSOR_GLIDE_MS"] = str(self.cursor_glide_ms)
        env["AGENTDESK_SETTLE_MS"] = str(self.settle_ms)
        return env


def load_settings(
    *,
    bind: str | None = None,
    host: str | None = None,
    port: int | None = None,
    token_file: str | None = None,
    environ: dict[str, str] | None = None,
) -> Settings:
    env = os.environ if environ is None else environ
    bind_value = bind or env.get("AGENTDESK_REMOTE_BIND")
    parsed_host, parsed_port = parse_bind(
        bind_value,
        host=host or env.get("AGENTDESK_REMOTE_HOST"),
        port=port if port is not None else (
            int(env["AGENTDESK_REMOTE_PORT"]) if env.get("AGENTDESK_REMOTE_PORT") else None
        ),
    )
    token_path = Path(token_file) if token_file else Path(
        env.get("AGENTDESK_REMOTE_TOKEN_FILE") or default_token_path()
    )
    token = load_token(env, token_path)
    scale = float(env.get("AGENTDESK_REMOTE_SCALE", "1"))
    if scale <= 0 or scale > 1:
        raise ValueError("AGENTDESK_REMOTE_SCALE must be in (0, 1]")
    quality = int(env.get("AGENTDESK_REMOTE_JPEG_QUALITY", "75"))
    if quality < 1 or quality > 100:
        raise ValueError("AGENTDESK_REMOTE_JPEG_QUALITY must be 1-100")
    return Settings(
        host=parsed_host or DEFAULT_HOST,
        port=parsed_port or DEFAULT_PORT,
        token=token,
        token_file=token_path,
        role=env.get("AGENTDESK_REMOTE_ROLE", "operator"),
        command=find_agentdesk(env),
        jpeg_quality=quality,
        scale=scale,
        screen_width=int(env.get("AGENTDESK_REMOTE_WIDTH", str(DEFAULT_WIDTH))),
        screen_height=int(env.get("AGENTDESK_REMOTE_HEIGHT", str(DEFAULT_HEIGHT))),
        settle_ms=int(env.get("AGENTDESK_REMOTE_SETTLE_MS", "150")),
        cursor_glide_ms=int(env.get("AGENTDESK_REMOTE_CURSOR_GLIDE_MS", "0")),
        stop_on_exit=False,
        screenshot_format=env.get("AGENTDESK_REMOTE_SCREENSHOT_FORMAT", "jpeg"),
    )
