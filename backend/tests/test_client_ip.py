"""The client address is resolved in exactly one place."""

from types import SimpleNamespace

from app.services.client_ip import client_ip


def _peer(host: str | None):
    """Anything with a .client attribute, like Request and WebSocket have."""
    return SimpleNamespace(client=SimpleNamespace(host=host) if host is not None else None)


def test_returns_the_peer_address():
    assert client_ip(_peer("203.0.113.9")) == "203.0.113.9"  # type: ignore[arg-type]


def test_without_a_peer_the_answer_is_unknown():
    assert client_ip(_peer(None)) == "unknown"  # type: ignore[arg-type]


def test_a_forwarded_header_alone_is_not_trusted():
    """uvicorn decides about X-Forwarded-For; the helper never reads a header itself."""
    request = _peer("127.0.0.1")
    request.headers = {"x-forwarded-for": "203.0.113.9"}
    assert client_ip(request) == "127.0.0.1"  # type: ignore[arg-type]
