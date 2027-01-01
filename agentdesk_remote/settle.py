"""Adaptive settle: wait until capture damage stops instead of a fixed sleep."""

from __future__ import annotations

import time

from .capture import CaptureHub, Frame


def wait_until_settled(
    hub: CaptureHub,
    timeout: float = 0.8,
    stable_frames: int = 2,
    poll: float = 0.03,
) -> Frame | None:
    deadline = time.time() + timeout
    last_digest = None
    stable = 0
    latest = hub.latest()
    while time.time() < deadline:
        frame = hub.latest()
        if frame is not None:
            latest = frame
            if frame.digest == last_digest:
                stable += 1
                if stable >= stable_frames:
                    return frame
            else:
                stable = 0
                last_digest = frame.digest
        time.sleep(poll)
    return latest
