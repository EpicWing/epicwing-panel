"""One place that answers: which address counts as the client address?

The value comes from the connection, not from a request header. uvicorn replaces
the peer address with X-Forwarded-For for connections that come from the local
reverse proxy (default: 127.0.0.1 and ::1), so behind the shipped nginx setup
this already is the real client. If another proxy or a CDN sits in front of
nginx, only nginx can turn the header back into the real address (module
real_ip, see docs/INSTALL.md). Keeping this in one function means the panel
never has a second, differently written rule for the same question.
"""

from fastapi import Request, WebSocket


def client_ip(request: Request | WebSocket) -> str:
    """The peer address of the connection, "unknown" if there is none."""
    peer = request.client
    return peer.host if peer is not None else "unknown"
