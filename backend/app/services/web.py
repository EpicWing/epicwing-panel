"""Web hosting helpers shared by the API, build_spec and the sync to the agent."""

import json
import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Egg, NodeWebSettings, Server, ServerDomain

# proxy.apply and proxy.status came with agent 0.4.0.
MIN_AGENT_VERSION = (0, 4, 0)


def agent_supports_web(version: str | None) -> bool:
    """Unknown versions (for example "dev") are allowed, the agent reports errors itself.
    A node that never reported a version is treated as too old."""
    if not version:
        return False
    match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        return True
    return tuple(int(part) for part in match.groups()) >= MIN_AGENT_VERSION


def node_settings(db: Session, node_id: uuid.UUID) -> NodeWebSettings | None:
    return db.get(NodeWebSettings, node_id)


def web_ready(settings: NodeWebSettings | None) -> bool:
    """Web hosting is on and the node has the address domains must point to."""
    return bool(settings and settings.web_enabled and settings.web_ipv4)


def egg_web_config(egg: Egg | None) -> dict[str, Any] | None:
    """The "web" section of the egg config, None for an egg without it."""
    if egg is None:
        return None
    try:
        config = json.loads(egg.config or "{}")
    except (TypeError, ValueError):
        return None
    web = config.get("web") if isinstance(config, dict) else None
    return web if isinstance(web, dict) else None


def egg_web_port(egg: Egg | None) -> int | None:
    """A fixed port from the egg's web section. With port_env (normally SERVER_PORT)
    the site listens on the server's primary port, which is the default anyway."""
    web = egg_web_config(egg)
    port = web.get("port") if web else None
    if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
        return port
    return None


def domain_count(db: Session, server_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(ServerDomain)
            .where(ServerDomain.server_id == server_id)
        )
        or 0
    )


def is_web_server(db: Session, server: Server) -> bool:
    """A web server has an egg with a web section or at least one domain. It gets no
    published ports and is only reached through the node's proxy."""
    if egg_web_config(db.get(Egg, server.egg_id)) is not None:
        return True
    return domain_count(db, server.id) > 0
