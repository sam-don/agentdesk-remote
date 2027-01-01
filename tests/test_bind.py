import pytest

from agentdesk_remote.bind import BindError, parse_bind, require_loopback


def test_default_bind_is_loopback():
    assert parse_bind() == ("127.0.0.1", 8765)
    assert parse_bind("127.0.0.1:8765") == ("127.0.0.1", 8765)
    assert parse_bind("[::1]:9000") == ("::1", 9000)
    require_loopback("localhost")


def test_refuse_non_loopback_bind():
    with pytest.raises(BindError, match="loopback"):
        parse_bind("0.0.0.0:8765")
    with pytest.raises(BindError, match="loopback"):
        require_loopback("192.168.1.10")
    with pytest.raises(BindError, match="loopback"):
        parse_bind(host="8.8.8.8", port=8765)
