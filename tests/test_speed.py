import time

from agentdesk_remote.capture import CaptureHub
from agentdesk_remote.elements import list_elements
from agentdesk_remote.settle import wait_until_settled


def test_adaptive_settle_returns_a_frame():
    hub = CaptureHub(fps=20, source="synthetic")
    hub.start()
    try:
        time.sleep(0.08)
        frame = wait_until_settled(hub, timeout=0.5, stable_frames=1)
        assert frame is not None
        assert frame.jpeg[:2] == b"\xff\xd8"
    finally:
        hub.stop()


def test_elements_reports_unavailable_without_a_tree():
    result = list_elements(None)
    assert result["elements"] == []
    assert result["source"] in {"none", "atspi", "ocr"}
