import pytest

from agentdesk_remote.images import convert_to_jpeg, png_size
from tests.pngutil import make_png


def test_png_size():
    png = make_png(40, 20)
    assert png_size(png) == (40, 20)


def test_convert_to_jpeg_when_encoder_available():
    pytest.importorskip("PIL")
    jpeg, mime = convert_to_jpeg(make_png(40, 20), quality=75, scale=0.5)
    assert mime == "image/jpeg"
    assert jpeg[:2] == b"\xff\xd8"
