"""Static Bearer token loading and constant-time comparison.

The token is read from AGENTDESK_REMOTE_TOKEN or a file. It is never logged.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path


class AuthError(RuntimeError):
    """Raised when the server cannot start because auth is not configured."""


def default_token_path() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "agentdesk-remote" / "token"


def load_token(
    environ: dict[str, str] | None = None,
    token_file: str | Path | None = None,
) -> str:
    """Return the shared Bearer token, or raise AuthError if it is missing."""
    env = os.environ if environ is None else environ
    raw = env.get("AGENTDESK_REMOTE_TOKEN")
    if raw is not None:
        token = raw.strip()
        if not token:
            raise AuthError("AGENTDESK_REMOTE_TOKEN is set but empty")
        return token

    path = Path(token_file) if token_file else Path(
        env.get("AGENTDESK_REMOTE_TOKEN_FILE") or default_token_path()
    )
    try:
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = 0
    except OSError as exc:
        raise AuthError(f"cannot stat token file {path}: {exc}") from exc
    if mode & 0o077:
        raise AuthError(
            f"token file {path} is readable by other users (mode {mode:o}); run chmod 600 on it"
        )
    try:
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise AuthError(
            f"Bearer token missing: set AGENTDESK_REMOTE_TOKEN or create {path}"
        ) from exc
    except OSError as exc:
        raise AuthError(f"cannot read token file {path}: {exc}") from exc
    if not token:
        raise AuthError(f"token file {path} is empty")
    return token


def tokens_match(provided: str, expected: str) -> bool:
    """Compare tokens in constant time, including when lengths differ."""
    if not provided or not expected:
        return False
    left = hashlib.sha256(provided.encode("utf-8")).digest()
    right = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(left, right)


def bearer_from_header(header: str | None) -> str | None:
    if not header:
        return None
    scheme, _, rest = header.partition(" ")
    if scheme.lower() != "bearer" or not rest.strip():
        return None
    return rest.strip()


def authorize(header: str | None, expected: str) -> bool:
    provided = bearer_from_header(header)
    if provided is None:
        return False
    return tokens_match(provided, expected)


COOKIE_NAME = "agentdesk_remote"


def cookie_token(header: str | None) -> str | None:
    if not header:
        return None
    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE_NAME and value:
            return value
    return None


def request_authorized(authorization: str | None, cookie: str | None, expected: str) -> bool:
    if authorize(authorization, expected):
        return True
    provided = cookie_token(cookie)
    return bool(provided) and tokens_match(provided, expected)
