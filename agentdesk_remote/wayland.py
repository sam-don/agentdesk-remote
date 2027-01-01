"""Discover the host Hyprland session from /run/user/$UID/hypr/*/hyprland.lock.

Nested instances (including the agentdesk sandbox) are skipped. The laptop SSH
wrapper uses the same lock-file scan; systemd user units need it because they
do not inherit a graphical session environment.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


class WaylandDiscoveryError(RuntimeError):
    """Raised when no host Hyprland session can be found."""


def runtime_dir(uid: int | None = None) -> Path:
    if os.environ.get("XDG_RUNTIME_DIR"):
        return Path(os.environ["XDG_RUNTIME_DIR"])
    return Path(f"/run/user/{os.getuid() if uid is None else uid}")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def read_lock(lock_path: Path) -> tuple[int, str] | None:
    try:
        lines = lock_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if not lines:
        return None
    try:
        pid = int(lines[0].strip())
    except ValueError:
        return None
    display = lines[1].strip() if len(lines) > 1 else ""
    return pid, display


def _cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\x00", b" ").decode(errors="replace")


def _comm(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _ppid(pid: int) -> int:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return int(stat.rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def nested_signatures(runtime: Path) -> set[str]:
    found: set[str] = set()
    state_path = runtime / "agentdesk" / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return found
    instance = state.get("instance")
    if instance:
        found.add(str(instance))
    return found


def is_nested_instance(pid: int, signature: str, runtime: Path) -> bool:
    if signature in nested_signatures(runtime):
        return True
    cmdline = _cmdline(pid).lower()
    if "--config" in cmdline and "agentdesk" in cmdline:
        return True
    parent = _ppid(pid)
    if parent and _comm(parent) in {"Hyprland", "hyprland"}:
        return True
    return False


def list_instances(runtime: Path | None = None) -> list[dict]:
    root = (runtime or runtime_dir()) / "hypr"
    instances = []
    if not root.is_dir():
        return instances
    for lock in sorted(root.glob("*/hyprland.lock")):
        parsed = read_lock(lock)
        if not parsed:
            continue
        pid, display = parsed
        signature = lock.parent.name
        alive = pid_alive(pid)
        nested = is_nested_instance(pid, signature, runtime or runtime_dir())
        instances.append(
            {
                "signature": signature,
                "pid": pid,
                "wayland_display": display,
                "alive": alive,
                "nested": nested,
                "lock": str(lock),
            }
        )
    return instances


def discover_host_session(runtime: Path | None = None) -> dict:
    """Return the host Hyprland instance, skipping nested compositors."""
    runtime = runtime or runtime_dir()
    hosts = [
        item
        for item in list_instances(runtime)
        if item["alive"] and not item["nested"] and item["wayland_display"]
    ]
    if not hosts:
        raise WaylandDiscoveryError(
            f"no host Hyprland session under {runtime / 'hypr'}; "
            "run as the same user as the graphical session"
        )
    current = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if current:
        for item in hosts:
            if item["signature"] == current:
                return item
    hosts.sort(key=lambda item: item["pid"])
    return hosts[0]


def session_environment(runtime: Path | None = None) -> dict[str, str]:
    runtime = runtime or runtime_dir()
    host = discover_host_session(runtime)
    env = {
        "XDG_RUNTIME_DIR": str(runtime),
        "HYPRLAND_INSTANCE_SIGNATURE": host["signature"],
        "WAYLAND_DISPLAY": host["wayland_display"],
    }
    bus = runtime / "bus"
    if bus.exists():
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
    return env


def apply_session_environment(runtime: Path | None = None) -> dict[str, str]:
    env = session_environment(runtime)
    os.environ.update(env)
    return env


def write_session_env_file(path: Path, runtime: Path | None = None) -> dict[str, str]:
    env = session_environment(runtime)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{key}={value}" for key, value in env.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return env
