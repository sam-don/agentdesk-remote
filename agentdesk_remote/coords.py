"""Map click coordinates between a scaled screenshot and the 1280x800 desktop."""

from __future__ import annotations

DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 800


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def map_to_desktop(
    x: int | float,
    y: int | float,
    scale: float,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> tuple[int, int]:
    """Convert a point in the latest screenshot back to desktop pixels."""
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")
    desktop_x = int(round(float(x) / scale))
    desktop_y = int(round(float(y) / scale))
    return clamp(desktop_x, 0, max(0, width - 1)), clamp(desktop_y, 0, max(0, height - 1))


def map_to_screenshot(
    x: int | float,
    y: int | float,
    scale: float,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> tuple[int, int]:
    """Convert a desktop point into the latest screenshot's pixel space."""
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")
    shot_w = max(1, int(round(width * scale)))
    shot_h = max(1, int(round(height * scale)))
    shot_x = int(round(float(x) * scale))
    shot_y = int(round(float(y) * scale))
    return clamp(shot_x, 0, shot_w - 1), clamp(shot_y, 0, shot_h - 1)


def map_region_to_desktop(
    region: list | tuple,
    scale: float,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> list[int]:
    if len(region) != 4:
        raise ValueError("region must be [x1, y1, x2, y2]")
    x1, y1 = map_to_desktop(region[0], region[1], scale, width, height)
    x2, y2 = map_to_desktop(region[2], region[3], scale, width, height)
    return [x1, y1, x2, y2]


def map_args_to_desktop(
    args: dict,
    scale: float,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> dict:
    """Return a copy of tool arguments with screenshot-space points mapped back."""
    mapped = dict(args)
    for key in ("coordinate", "start_coordinate"):
        value = mapped.get(key)
        if isinstance(value, (list, tuple)) and len(value) == 2:
            mapped[key] = list(map_to_desktop(value[0], value[1], scale, width, height))
    region = mapped.get("region")
    if isinstance(region, (list, tuple)) and len(region) == 4:
        mapped["region"] = map_region_to_desktop(region, scale, width, height)
    return mapped
