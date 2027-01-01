import os
import sys
from pathlib import Path

from agentdesk_remote.bridge import Bridge
from agentdesk_remote.child import StdioChild
from agentdesk_remote.config import Settings
from agentdesk_remote.runtime import Runtime

FAKE = Path(__file__).resolve().parent / "fake_stdio_server.py"


def test_annotate_sets_viewer_shapes():
    settings = Settings(token="t", command=[sys.executable, str(FAKE)])
    child = StdioChild(settings.command, os.environ.copy())
    child.start()
    child.initialize()
    bridge = Bridge(child, settings)
    runtime = Runtime(settings, bridge)
    try:
        result = bridge.handle(
            "tools/call",
            {
                "name": "annotate",
                "arguments": {"shapes": [{"kind": "circle", "x": 10, "y": 20, "r": 8}]},
            },
        )
        assert "Annotated 1" in result["content"][0]["text"]
        assert runtime.control.annotations[0]["kind"] == "circle"
    finally:
        child.close()
