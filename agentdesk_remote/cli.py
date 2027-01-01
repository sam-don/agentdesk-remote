"""Command line for agentdesk-remote."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path

from . import __version__
from .auth import AuthError
from .bind import BindError
from .bridge import Bridge
from .child import StdioChild
from .config import load_settings
from .http import serve
from .runtime import Runtime
from .wayland import (
    WaylandDiscoveryError,
    apply_session_environment,
    session_environment,
    write_session_env_file,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentdesk-remote", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    serve_p = sub.add_parser("serve", help="run the authenticated Streamable HTTP MCP server")
    serve_p.add_argument("--bind", help="listen address, loopback only (default 127.0.0.1:8765)")
    serve_p.add_argument("--host", help="listen host, loopback only")
    serve_p.add_argument("--port", type=int, help="listen port (default 8765)")
    serve_p.add_argument("--token-file", help="path to the Bearer token file")
    serve_p.add_argument(
        "--skip-wayland-discovery",
        action="store_true",
        help="do not scan Hyprland lock files (used by tests)",
    )

    sub.add_parser("discover", help="print the host Hyprland session environment as JSON")
    prep = sub.add_parser("prepare", help="write session.env for the systemd user units")
    prep.add_argument(
        "--env-file",
        default="",
        help="destination env file (default $XDG_RUNTIME_DIR/agentdesk-remote/session.env)",
    )

    args = parser.parse_args(argv)
    try:
        if args.cmd == "discover":
            print(json.dumps(session_environment(), indent=2))
            return 0
        if args.cmd == "prepare":
            runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
            env_file = (
                Path(args.env_file)
                if args.env_file
                else runtime / "agentdesk-remote" / "session.env"
            )
            env = write_session_env_file(env_file)
            print(json.dumps({"env_file": str(env_file), "session": env}))
            return 0
        if args.cmd == "serve":
            return cmd_serve(args)
    except (AuthError, BindError, WaylandDiscoveryError, ValueError) as exc:
        print(f"agentdesk-remote: {exc}", file=sys.stderr)
        return 1
    raise AssertionError(args.cmd)


def cmd_serve(args: argparse.Namespace) -> int:
    settings = load_settings(
        bind=args.bind,
        host=args.host,
        port=args.port,
        token_file=args.token_file,
    )
    if not args.skip_wayland_discovery:
        try:
            apply_session_environment()
        except WaylandDiscoveryError as exc:
            print(f"agentdesk-remote: {exc}", file=sys.stderr)
            print(
                "agentdesk-remote: continuing; agentdesk still needs the host Hyprland session",
                file=sys.stderr,
            )
    child = StdioChild(settings.command, settings.child_environment())
    child.start()
    child.initialize()
    bridge = Bridge(child, settings)
    runtime = Runtime(settings, bridge)
    runtime.start()
    httpd = serve(bridge, settings.host, settings.port, settings.token, runtime)

    def stop(*_args: object) -> None:
        httpd.shutdown()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
        runtime.stop()
        child.close()
    return 0
