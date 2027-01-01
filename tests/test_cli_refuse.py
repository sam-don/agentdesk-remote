import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin" / "agentdesk-remote"


def run_cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged.update(env)
    return subprocess.run(
        [sys.executable, str(BIN), *args],
        capture_output=True,
        text=True,
        env=merged,
        timeout=10,
    )


def test_serve_refuses_missing_token(tmp_path: Path):
    result = run_cli(
        ["serve", "--skip-wayland-discovery", "--token-file", str(tmp_path / "missing")],
        {"AGENTDESK_REMOTE_TOKEN": ""},
    )
    # Empty env token is treated as set-but-empty.
    assert result.returncode == 1
    assert "token" in result.stderr.lower()


def test_serve_refuses_missing_token_file(tmp_path: Path):
    env = os.environ.copy()
    env.pop("AGENTDESK_REMOTE_TOKEN", None)
    result = subprocess.run(
        [
            sys.executable,
            str(BIN),
            "serve",
            "--skip-wayland-discovery",
            "--token-file",
            str(tmp_path / "nope"),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert result.returncode == 1
    assert "missing" in result.stderr.lower() or "token" in result.stderr.lower()


def test_serve_refuses_non_loopback_bind(tmp_path: Path):
    token = tmp_path / "token"
    token.write_text("cli-token\n", encoding="utf-8")
    env = os.environ.copy()
    env.pop("AGENTDESK_REMOTE_TOKEN", None)
    result = subprocess.run(
        [
            sys.executable,
            str(BIN),
            "serve",
            "--skip-wayland-discovery",
            "--token-file",
            str(token),
            "--bind",
            "0.0.0.0:8765",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert result.returncode == 1
    assert "loopback" in result.stderr.lower()
