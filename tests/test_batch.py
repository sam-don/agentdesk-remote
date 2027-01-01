import pytest

from agentdesk_remote.batch import BatchError, parse_batch


def test_parse_tool_argument_form():
    actions, screenshot = parse_batch(
        {
            "actions": [
                {"tool": "computer", "arguments": {"action": "left_click", "coordinate": [10, 20]}},
                {"tool": "computer", "arguments": {"action": "type", "text": "hello"}},
            ]
        }
    )
    assert screenshot is True
    assert actions[0]["tool"] == "computer"
    assert actions[1]["arguments"]["text"] == "hello"


def test_parse_bare_computer_actions():
    actions, screenshot = parse_batch(
        {
            "screenshot": False,
            "actions": [
                {"action": "left_click", "coordinate": [1, 2]},
                {"action": "key", "text": "Return"},
            ],
        }
    )
    assert screenshot is False
    assert actions[0] == {
        "tool": "computer",
        "arguments": {"action": "left_click", "coordinate": [1, 2]},
    }


def test_parse_rejects_bad_payloads():
    with pytest.raises(BatchError, match="non-empty"):
        parse_batch({"actions": []})
    with pytest.raises(BatchError, match="object"):
        parse_batch(None)
    with pytest.raises(BatchError, match="tool"):
        parse_batch({"actions": [{"tool": "shell", "arguments": {}}]})
    with pytest.raises(BatchError, match="true or false"):
        parse_batch({"actions": [{"action": "screenshot"}], "screenshot": "yes"})
    with pytest.raises(BatchError, match="at most"):
        parse_batch({"actions": [{"action": "wait"}] * 26})
