from pathlib import Path

from agentdesk_remote.audit import write_event
from agentdesk_remote.safety import SafetyGate


def test_risky_text_needs_confirm():
    gate = SafetyGate()
    assert gate.needs_confirm("computer", {"action": "type", "text": "please send the mail"})
    assert gate.needs_confirm("computer", {"action": "left_click", "coordinate": [1, 2]}) is None


def test_hold_and_confirm_round_trip():
    gate = SafetyGate()
    held = gate.hold("computer", {"action": "type", "text": "delete"}, "delete")
    confirm_id = held["needs_confirm"]
    popped = gate.pop(confirm_id)
    assert popped["tool"] == "computer"
    assert gate.pop(confirm_id) is None


def test_audit_redacts_secrets(tmp_path: Path):
    path = tmp_path / "audit.jsonl"
    write_event("login", {"token": "super-secret", "tool": "computer"}, path)
    text = path.read_text(encoding="utf-8")
    assert "super-secret" not in text
    assert "[redacted]" in text
    assert "computer" in text
