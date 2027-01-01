import pytest

from agentdesk_remote.coords import (
    map_args_to_desktop,
    map_region_to_desktop,
    map_to_desktop,
    map_to_screenshot,
)


def test_identity_scale_keeps_desktop_pixels():
    assert map_to_desktop(100, 50, 1.0) == (100, 50)
    assert map_to_screenshot(100, 50, 1.0) == (100, 50)


def test_half_scale_maps_clicks_back_to_1280x800():
    assert map_to_desktop(320, 200, 0.5) == (640, 400)
    assert map_to_screenshot(640, 400, 0.5) == (320, 200)


def test_mapping_clamps_to_screen():
    assert map_to_desktop(-10, 900, 1.0) == (0, 799)
    assert map_to_desktop(2000, -4, 0.5) == (1279, 0)


def test_region_and_argument_mapping():
    assert map_region_to_desktop([10, 20, 30, 40], 0.5) == [20, 40, 60, 80]
    mapped = map_args_to_desktop(
        {
            "action": "left_click_drag",
            "coordinate": [10, 10],
            "start_coordinate": [4, 6],
            "region": [0, 0, 8, 8],
        },
        0.5,
    )
    assert mapped["coordinate"] == [20, 20]
    assert mapped["start_coordinate"] == [8, 12]
    assert mapped["region"] == [0, 0, 16, 16]


def test_scale_must_be_positive():
    with pytest.raises(ValueError):
        map_to_desktop(1, 1, 0)
