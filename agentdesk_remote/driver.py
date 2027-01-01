"""Optional in-process agentdesk driver with a persistent pointer.

If the upstream package is importable, actions skip the stdio hop. Otherwise
the wrapper keeps using the persistent `agentdesk mcp` child.
"""

from __future__ import annotations

import sys
from pathlib import Path


def agentdesk_roots() -> list[Path]:
    home = Path.home()
    return [
        home / ".config/omarchy/plugins/io.github.enricofranke.omarchy-computer-use",
        home / ".local/share/omarchy-computer-use",
        home / ".local/share/omarchy/plugins/io.github.enricofranke.omarchy-computer-use",
    ]


class FastDriver:
    def __init__(self):
        self.computer = None
        self.error = ""
        self._load()

    def available(self) -> bool:
        return self.computer is not None

    def close(self) -> None:
        if self.computer is not None:
            try:
                self.computer.close()
            except Exception:
                pass

    def _load(self) -> None:
        for root in agentdesk_roots():
            if (root / "agentdesk").is_dir() and str(root) not in sys.path:
                sys.path.insert(0, str(root))
        try:
            from agentdesk.computer import Computer
        except Exception as exc:
            self.error = f"upstream package not importable: {exc}"
            return
        try:
            self.computer = Computer()
            self.computer.cfg["cursor_glide_ms"] = 0
        except Exception as exc:
            self.error = f"could not start persistent driver: {exc}"
            self.computer = None
