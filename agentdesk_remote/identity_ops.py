"""High-level identity changes shared by MCP, HTTP headers, and the CLI."""

from __future__ import annotations

import json

from .audit import write_event
from .cursor_theme import apply_identity_cursor
from .identity import (
    Identity,
    IdentityError,
    clear_current,
    decode_avatar_base64,
    load_current,
    process_avatar,
    save_identity,
    set_avatar,
    set_current_from_name,
)


def current_identity() -> Identity | None:
    return load_current()


def snapshot(*, include_avatar: bool = False) -> dict:
    identity = load_current()
    if identity is None:
        return {"name": None, "slug": None, "has_avatar": False}
    return identity.public_dict(include_avatar=include_avatar)


def apply_current(*, force: bool = False) -> dict:
    return apply_identity_cursor(load_current(), force=force)


def declare_name(name: str) -> dict:
    identity = set_current_from_name(name)
    applied = apply_identity_cursor(identity)
    write_event("identity", {"action": "declare", "name": identity.name, "slug": identity.slug})
    return {"identity": identity.public_dict(), "cursor": applied}


def set_identity(
    *,
    name: str | None = None,
    avatar_base64: str | None = None,
    avatar_bytes: bytes | None = None,
) -> dict:
    png = None
    if avatar_bytes is not None:
        png = process_avatar(avatar_bytes)
    elif avatar_base64 is not None:
        png = process_avatar(decode_avatar_base64(avatar_base64))
    if name:
        identity = save_identity(name, png, keep_avatar=png is None)
    elif png is not None:
        identity = set_avatar(png)
    else:
        identity = load_current()
        if identity is None:
            raise IdentityError("identity set needs a name")
    applied = apply_identity_cursor(identity)
    write_event(
        "identity",
        {
            "action": "set",
            "name": identity.name,
            "slug": identity.slug,
            "has_avatar": identity.has_avatar,
        },
    )
    return {"identity": identity.public_dict(), "cursor": applied}


def clear_identity() -> dict:
    clear_current()
    applied = apply_identity_cursor(None, force=True)
    write_event("identity", {"action": "clear"})
    return {"identity": snapshot(), "cursor": applied}


IDENTITY_TOOL = {
    "name": "identity",
    "description": (
        "Set, get, or clear the bot identity shown on the sandbox cursor, "
        "viewer header, and action log. Name is at most 24 characters. "
        "avatar_base64 must be PNG, JPEG, or WebP up to 256 KB."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["set", "get", "clear"],
                "description": (
                    "set stores name/avatar, get returns the current identity, "
                    "clear removes it."
                ),
            },
            "name": {
                "type": "string",
                "description": "Display name, sanitised and capped at 24 characters.",
            },
            "avatar_base64": {
                "type": "string",
                "description": "Optional PNG, JPEG, or WebP avatar as base64 or a data URI.",
            },
        },
    },
}


def handle_tool(args: dict) -> dict:
    action = str(args.get("action") or "").strip().lower()
    if not action:
        if args.get("name") or args.get("avatar_base64"):
            action = "set"
        else:
            action = "get"
    if action == "get":
        identity = snapshot(include_avatar=True)
        return {"content": [{"type": "text", "text": _json(identity)}]}
    if action == "clear":
        result = clear_identity()
        return {"content": [{"type": "text", "text": _json(result)}]}
    if action == "set":
        result = set_identity(name=args.get("name"), avatar_base64=args.get("avatar_base64"))
        return {"content": [{"type": "text", "text": _json(result)}]}
    raise IdentityError("action must be set, get, or clear")


def _json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)
