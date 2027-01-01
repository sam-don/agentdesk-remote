from pathlib import Path

import pytest

from agentdesk_remote.auth import (
    AuthError,
    authorize,
    bearer_from_header,
    load_token,
    tokens_match,
)


def test_tokens_match_accepts_equal_secrets():
    assert tokens_match("abc123", "abc123")


def test_tokens_match_rejects_wrong_or_different_length():
    assert not tokens_match("abc123", "abc124")
    assert not tokens_match("short", "much-longer-token")
    assert not tokens_match("", "abc")
    assert not tokens_match("abc", "")


def test_bearer_header_parsing():
    assert bearer_from_header("Bearer secret-token") == "secret-token"
    assert bearer_from_header("bearer secret-token") == "secret-token"
    assert bearer_from_header("Basic abc") is None
    assert bearer_from_header(None) is None
    assert bearer_from_header("Bearer ") is None


def test_authorize_requires_matching_bearer():
    assert authorize("Bearer good-token", "good-token")
    assert not authorize("Bearer bad-token", "good-token")
    assert not authorize(None, "good-token")


def test_load_token_from_env_wins(tmp_path: Path):
    path = tmp_path / "token"
    path.write_text("from-file\n", encoding="utf-8")
    token = load_token({"AGENTDESK_REMOTE_TOKEN": " from-env "}, path)
    assert token == "from-env"


def test_load_token_from_file(tmp_path: Path):
    path = tmp_path / "token"
    path.write_text("file-token\n", encoding="utf-8")
    path.chmod(0o600)
    assert load_token({}, path) == "file-token"


def test_load_token_missing_and_empty(tmp_path: Path):
    missing = tmp_path / "missing"
    with pytest.raises(AuthError, match="missing"):
        load_token({}, missing)
    empty = tmp_path / "empty"
    empty.write_text("\n", encoding="utf-8")
    with pytest.raises(AuthError, match="empty"):
        load_token({}, empty)
    with pytest.raises(AuthError, match="empty"):
        load_token({"AGENTDESK_REMOTE_TOKEN": "  "}, missing)
