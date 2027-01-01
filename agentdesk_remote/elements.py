"""Best-effort element list from AT-SPI or OCR.

A private nested a11y bus is not started here: upstream nested D-Bus has
already been shown to steal the host document portal if started carelessly.
This module reads an existing session bus if one is reachable, then falls
back to tesseract OCR on the latest JPEG.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def list_elements(jpeg: bytes | None = None) -> dict:
    # The session accessibility bus belongs to the host desktop, not the sandbox,
    # so AT-SPI stays off unless the operator opts in explicitly.
    if os.environ.get("AGENTDESK_REMOTE_ATSPI") == "1":
        atspi = _atspi_elements()
    else:
        atspi = {"source": "atspi", "elements": [], "reason": "AT-SPI disabled (host bus)"}
    if atspi["elements"]:
        return atspi
    ocr = _ocr_elements(jpeg) if jpeg else {"source": "ocr", "elements": [], "reason": "no frame"}
    if ocr["elements"]:
        return ocr
    return {
        "source": "none",
        "elements": [],
        "reason": atspi.get("reason") or ocr.get("reason") or "no accessibility tree or OCR",
        "atspi": atspi,
        "ocr": ocr,
    }


def _atspi_elements() -> dict:
    try:
        import pyatspi  # type: ignore
    except Exception:
        try:
            import gi

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi
        except Exception as exc:
            return {"source": "atspi", "elements": [], "reason": f"AT-SPI unavailable: {exc}"}
        return _gi_atspi(Atspi)
    elements = []
    try:
        desktop = pyatspi.Registry.getDesktop(0)
        for app in desktop:
            if app is None:
                continue
            elements.extend(_walk_pyatspi(app, app.name or "app"))
            if len(elements) >= 80:
                break
    except Exception as exc:
        return {"source": "atspi", "elements": [], "reason": str(exc)}
    return {"source": "atspi", "elements": elements[:80]}


def _walk_pyatspi(node, prefix: str) -> list[dict]:
    found = []
    try:
        name = node.name or ""
        role = node.getRoleName()
        extents = node.queryComponent().getExtents(0) if node.queryComponent() else None
    except Exception:
        return found
    if name or role in {"push button", "link", "entry", "menu item"}:
        item = {"name": name, "role": role, "path": prefix}
        if extents:
            item["bbox"] = [extents.x, extents.y, extents.width, extents.height]
            item["click"] = [extents.x + extents.width // 2, extents.y + extents.height // 2]
        found.append(item)
    try:
        for child in node:
            found.extend(_walk_pyatspi(child, prefix))
            if len(found) >= 80:
                break
    except Exception:
        pass
    return found


def _gi_atspi(Atspi) -> dict:
    try:
        desktop = Atspi.get_desktop(0)
        count = desktop.get_child_count()
    except Exception as exc:
        return {"source": "atspi", "elements": [], "reason": str(exc)}
    elements = []
    for i in range(min(count, 20)):
        try:
            app = desktop.get_child_at_index(i)
            name = app.get_name()
            elements.append({"name": name, "role": "application", "path": name})
        except Exception:
            continue
    return {"source": "atspi", "elements": elements}


def _ocr_elements(jpeg: bytes) -> dict:
    if not shutil.which("tesseract"):
        return {"source": "ocr", "elements": [], "reason": "tesseract is not installed"}
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / "frame.jpg"
        image.write_bytes(jpeg)
        result = subprocess.run(
            ["tesseract", str(image), "stdout", "tsv"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    if result.returncode != 0:
        return {"source": "ocr", "elements": [], "reason": result.stderr.strip() or "ocr failed"}
    elements = []
    lines = result.stdout.splitlines()
    if not lines:
        return {"source": "ocr", "elements": []}
    headers = lines[0].split("\t")
    for line in lines[1:]:
        row = dict(zip(headers, line.split("\t")))
        text = (row.get("text") or "").strip()
        if not text:
            continue
        try:
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
        except (KeyError, ValueError):
            continue
        elements.append(
            {
                "name": text,
                "role": "ocr",
                "bbox": [x, y, w, h],
                "click": [x + w // 2, y + h // 2],
            }
        )
        if len(elements) >= 80:
            break
    return {"source": "ocr", "elements": elements}
