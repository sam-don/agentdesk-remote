import pytest

from agentdesk_remote.act import ActError, run_act


def test_act_requires_goal_and_endpoint():
    with pytest.raises(ActError, match="goal"):
        run_act("", observe=lambda: {}, execute=lambda *_: {})
    with pytest.raises(ActError, match="VISION_URL"):
        run_act("open mail", observe=lambda: {}, execute=lambda *_: {}, environ={})


def test_act_runs_local_loop_with_fake_transport():
    calls = []

    def observe():
        return {"content": [{"type": "image", "data": "abc", "mimeType": "image/jpeg"}]}

    def execute(tool, arguments):
        calls.append((tool, arguments))
        return {"content": [{"type": "text", "text": "clicked"}]}

    decisions = [
        {"choices": [{"message": {"content": '{"action":"left_click","coordinate":[10,20]}'}}]},
        {"choices": [{"message": {"content": '{"done": true, "reason": "ok"}'}}]},
    ]

    def transport(payload, cfg):
        return decisions.pop(0)

    report = run_act(
        "click the button",
        observe=observe,
        execute=execute,
        transport=transport,
        environ={"AGENTDESK_REMOTE_VISION_URL": "http://127.0.0.1:9"},
    )
    assert calls[0][0] == "computer"
    assert calls[0][1]["action"] == "left_click"
    assert report["steps"][-1]["done"] is True
