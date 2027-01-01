import os
from pathlib import Path

from agentdesk_remote.wayland import discover_host_session, list_instances, read_lock


def _write_lock(root: Path, signature: str, pid: int, display: str) -> None:
    folder = root / "hypr" / signature
    folder.mkdir(parents=True)
    (folder / "hyprland.lock").write_text(f"{pid}\n{display}\n", encoding="utf-8")


def test_read_lock(tmp_path: Path):
    lock = tmp_path / "hyprland.lock"
    lock.write_text("123\nwayland-1\n", encoding="utf-8")
    assert read_lock(lock) == (123, "wayland-1")


def test_discover_skips_nested_and_dead(tmp_path: Path):
    runtime = tmp_path
    host_pid = os.getpid()
    _write_lock(runtime, "hostsig", host_pid, "wayland-1")
    _write_lock(runtime, "nestedsig", host_pid, "wayland-2")
    _write_lock(runtime, "deadsig", 999999, "wayland-3")
    state = runtime / "agentdesk"
    state.mkdir()
    (state / "state.json").write_text('{"instance": "nestedsig"}', encoding="utf-8")

    instances = {item["signature"]: item for item in list_instances(runtime)}
    assert instances["hostsig"]["nested"] is False
    assert instances["nestedsig"]["nested"] is True
    assert instances["deadsig"]["alive"] is False

    host = discover_host_session(runtime)
    assert host["signature"] == "hostsig"
    assert host["wayland_display"] == "wayland-1"
