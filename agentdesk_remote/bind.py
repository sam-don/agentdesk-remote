"""Loopback bind checks. The HTTP server refuses any non-local address."""

from __future__ import annotations

import ipaddress

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


class BindError(RuntimeError):
    """Raised when the configured listen address is not loopback."""


def parse_bind(
    value: str | None = None, host: str | None = None, port: int | None = None
) -> tuple[str, int]:
    """Return (host, port). `value` may be host, host:port, or [ipv6]:port."""
    if value:
        text = value.strip()
        if text.startswith("["):
            end = text.find("]")
            if end < 0:
                raise BindError(f"invalid bind address {value!r}")
            host = text[1:end]
            rest = text[end + 1 :]
            if rest.startswith(":"):
                port = int(rest[1:])
        elif text.count(":") == 1:
            host, port_text = text.split(":", 1)
            port = int(port_text)
        elif ":" in text:
            host = text
        else:
            host = text
    host = (host or DEFAULT_HOST).strip()
    port = DEFAULT_PORT if port is None else int(port)
    if port < 1 or port > 65535:
        raise BindError(f"port must be 1-65535, got {port}")
    require_loopback(host)
    return host, port


def require_loopback(host: str) -> None:
    name = host.strip().lower()
    if name in LOOPBACK_HOSTS:
        return
    try:
        addr = ipaddress.ip_address(name)
    except ValueError as exc:
        raise BindError(
            f"bind address {host!r} is not loopback; refuse to listen off localhost"
        ) from exc
    if not addr.is_loopback:
        raise BindError(
            f"bind address {host!r} is not loopback; refuse to listen off localhost"
        )
