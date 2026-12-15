"""Keeps the proxy of each web node in line with the domains in the panel.

- DNS: new domains are checked until they point to the node (pending_dns ->
  pending_cert). Only then they go to the proxy, which keeps Let's Encrypt from
  failing (and rate limiting) on domains that are not ready.
- Apply: the complete set of a node goes out with proxy.apply. Changes only mark the
  node; the loop sends after a short quiet time and not more often than every
  MIN_APPLY_SECONDS, because every apply reloads the proxy. A reconnect of the agent
  sends right away.
- Status: proxy.status is read regularly and after an apply. Certificate state and
  expiry are stored per domain, a certificate that runs out in less than
  CERT_WARN_DAYS days raises a notification.
"""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agentlink import commands
from app.agentlink.commands import AgentOffline
from app.agentlink.registry import registry
from app.models import Node, NodeWebSettings, Server, ServerDomain
from app.services import web_domains
from app.services.notify import notify
from app.services.web import agent_supports_web, web_ready

log = logging.getLogger("epicwing.web")

LOOP_SECONDS = 5
DEBOUNCE_SECONDS = 5
MIN_APPLY_SECONDS = 30
STATUS_EVERY_SECONDS = 600
STATUS_AFTER_APPLY_SECONDS = 45
# New domains are checked every minute during the first hour, then every 15 minutes.
DNS_FAST_SECONDS = 60
DNS_FAST_WINDOW = timedelta(hours=1)
DNS_SLOW_SECONDS = 900
DNS_TIMEOUT_SECONDS = 10
CERT_WARN_DAYS = 14
MAX_STATUS_PAGES = 200

# Domains that go to the proxy. pending_dns and disabled stay out.
PROXIED = ("pending_cert", "active", "error")

PROXY_STATUS_MESSAGES = {
    "running": "The proxy is running.",
    "applied": "The configuration was sent to the proxy.",
    "stopped": "The proxy is not running on the node.",
    "out_of_sync": "The proxy has an older configuration, it is sent again.",
    "disabled_on_node": "Web hosting is not enabled in the policy.json of the node.",
    "agent_too_old": "The agent on this node is too old for web hosting. Update it to 0.4.0.",
    "port_in_use": "Port 80 or 443 is in use on the node, the proxy cannot start.",
    "error": "The proxy reported an error.",
}


@dataclass
class _NodeState:
    dirty_since: float | None = None
    force: bool = False
    last_apply: float = 0.0
    next_status: float = 0.0


@dataclass
class _State:
    nodes: dict[uuid.UUID, _NodeState] = field(default_factory=dict)
    # (domain id, expiry date) pairs that already raised a warning.
    warned: set[tuple[uuid.UUID, str]] = field(default_factory=set)

    def node(self, node_id: uuid.UUID) -> _NodeState:
        return self.nodes.setdefault(node_id, _NodeState())


state = _State()


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def mark_dirty(node_id: uuid.UUID, now: float | None = None) -> None:
    """The domains of the node changed, the proxy gets the new set soon."""
    node = state.node(node_id)
    if node.dirty_since is None:
        node.dirty_since = time.monotonic() if now is None else now


def on_agent_connected(node_id: uuid.UUID) -> None:
    """After a reconnect the agent may have lost or never had the configuration."""
    node = state.node(node_id)
    node.dirty_since = node.dirty_since or time.monotonic()
    node.force = True
    node.next_status = 0.0


def due_for_apply(node_id: uuid.UUID, now: float) -> bool:
    node = state.nodes.get(node_id)
    if node is None or node.dirty_since is None:
        return False
    if node.force:
        return True
    return now - node.dirty_since >= DEBOUNCE_SECONDS and now - node.last_apply >= (
        MIN_APPLY_SECONDS
    )


def desired_routes(db: Session, node_id: uuid.UUID) -> list[dict[str, Any]]:
    """All domains of the node that the proxy should serve, sorted by domain."""
    from app.services.lifecycle import container_name

    rows = db.execute(
        select(ServerDomain.domain, ServerDomain.target_port, Server.id)
        .join(Server, Server.id == ServerDomain.server_id)
        .where(
            Server.node_id == node_id,
            Server.deleted_at.is_(None),
            ServerDomain.status.in_(PROXIED),
        )
        .order_by(ServerDomain.domain)
    ).all()
    return [
        {"domain": domain, "server": container_name(server_id), "port": port}
        for domain, port, server_id in rows
    ]


def _set_proxy(
    db: Session, settings: NodeWebSettings, status: str, error: str | None = None
) -> None:
    settings.proxy_status = status
    settings.proxy_last_error = (error or None) and error[:1024]
    db.commit()


async def apply_node(db: Session, node_id: uuid.UUID, now: float | None = None) -> bool:
    """Sends the complete set of domains to the node. True when the agent took it."""
    now = time.monotonic() if now is None else now
    node_state = state.node(node_id)
    node = db.get(Node, node_id)
    settings = db.get(NodeWebSettings, node_id)
    if node is None or settings is None:
        state.nodes.pop(node_id, None)
        return False
    if not agent_supports_web(node.agent_version):
        node_state.dirty_since = None
        node_state.force = False
        _set_proxy(db, settings, "agent_too_old")
        return False
    # With web hosting off the proxy gets an empty set, so it drops every domain.
    routes = desired_routes(db, node_id) if web_ready(settings) else []
    try:
        result = await commands.broker.send(node_id, "proxy.apply", {"domains": routes})
    except (AgentOffline, TimeoutError):
        return False
    node_state.last_apply = now
    node_state.dirty_since = None
    node_state.force = False
    if not result.ok:
        status = "port_in_use" if result.code == "PORT_IN_USE" else "error"
        log.warning("proxy.apply on node %s failed: %s", node_id, result.error)
        _set_proxy(db, settings, status, result.error)
        return False
    settings.proxy_last_sync_at = datetime.now(UTC)
    _set_proxy(db, settings, "applied")
    node_state.next_status = now + STATUS_AFTER_APPLY_SECONDS
    return True


async def _read_status(node_id: uuid.UUID) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """All pages of proxy.status. Returns the first page and every domain entry."""
    first: dict[str, Any] | None = None
    entries: list[dict[str, Any]] = []
    offset = 0
    for _ in range(MAX_STATUS_PAGES):
        params = {"offset": offset} if offset else {}
        result = await commands.broker.send(node_id, "proxy.status", params)
        if not result.ok:
            raise RuntimeError(result.error or "proxy.status failed")
        data = result.data or {}
        if first is None:
            first = data
        page = data.get("domains")
        if isinstance(page, list):
            entries.extend(e for e in page if isinstance(e, dict))
        following = data.get("next")
        if not isinstance(following, int) or following <= offset:
            break
        offset = following
    return first or {}, entries


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _apply_entries(db: Session, node_id: uuid.UUID, entries: list[dict[str, Any]]) -> None:
    by_domain = {e.get("domain"): e for e in entries if isinstance(e.get("domain"), str)}
    rows = db.scalars(
        select(ServerDomain)
        .join(Server, Server.id == ServerDomain.server_id)
        .where(
            Server.node_id == node_id,
            Server.deleted_at.is_(None),
            ServerDomain.status.in_(PROXIED),
        )
    ).all()
    now = datetime.now(UTC)
    for row in rows:
        entry = by_domain.get(row.domain)
        if entry is None:
            continue
        row.last_checked_at = now
        not_after = _parse_time(entry.get("not_after"))
        error = entry.get("error") if isinstance(entry.get("error"), str) else None
        cert_state = entry.get("state")
        if cert_state == "active":
            row.status = "active"
            row.cert_not_after = not_after
            row.last_error = None
        elif cert_state == "expired":
            row.status = "error"
            row.cert_not_after = not_after
            row.last_error = (error or "The certificate has expired.")[:1024]
        else:
            if row.status != "active":
                row.status = "pending_cert"
            row.last_error = error[:1024] if error else None
    db.commit()


def expiring_soon(db: Session, now: datetime) -> list[ServerDomain]:
    limit = now + timedelta(days=CERT_WARN_DAYS)
    rows = db.scalars(
        select(ServerDomain)
        .join(Server, Server.id == ServerDomain.server_id)
        .where(
            ServerDomain.status.in_(("active", "error")),
            ServerDomain.cert_not_after.is_not(None),
            Server.deleted_at.is_(None),
        )
    ).all()
    return [r for r in rows if _utc(r.cert_not_after) and _utc(r.cert_not_after) < limit]


def warn_expiring(db: Session, now: datetime | None = None) -> list[str]:
    """Notifies once per domain and certificate. Returns the warned domains."""
    now = now or datetime.now(UTC)
    warned: list[str] = []
    for row in expiring_soon(db, now):
        expiry = _utc(row.cert_not_after)
        key = (row.id, expiry.date().isoformat())
        if key in state.warned:
            continue
        state.warned.add(key)
        days = max(0, (expiry - now).days)
        text = (
            f"The certificate of {web_domains.display_name(row.domain)} expires in {days} "
            f"days ({expiry:%Y-%m-%d}). The proxy renews it on its own, so this usually "
            "means the renewal keeps failing. Check that the domain still points to the node."
        )
        notify(db, "Certificate expires soon", text)
        warned.append(row.domain)
    return warned


async def poll_status(db: Session, node_id: uuid.UUID, now: float | None = None) -> bool:
    """Reads proxy.status and stores the certificate state. True on success."""
    now = time.monotonic() if now is None else now
    node_state = state.node(node_id)
    node_state.next_status = now + STATUS_EVERY_SECONDS
    node = db.get(Node, node_id)
    settings = db.get(NodeWebSettings, node_id)
    if node is None or settings is None or not agent_supports_web(node.agent_version):
        return False
    try:
        first, entries = await _read_status(node_id)
    except (AgentOffline, TimeoutError):
        return False
    except RuntimeError as exc:
        _set_proxy(db, settings, "error", str(exc))
        return False
    if first.get("enabled") is False:
        _set_proxy(db, settings, "disabled_on_node")
        return True
    image = first.get("image")
    if isinstance(image, str):
        settings.proxy_version = image[:255]
    _apply_entries(db, node_id, entries)
    error = None
    agent_ca = first.get("acme_ca")
    if isinstance(agent_ca, str) and agent_ca and agent_ca != settings.acme_ca:
        error = (
            f"The node uses the {agent_ca} certificate authority, the panel is set to "
            f"{settings.acme_ca}. Change acme_ca in the policy.json of the node."
        )
    if first.get("running") is not True:
        status = "stopped"
    elif first.get("current") is False:
        status = "out_of_sync"
        mark_dirty(node_id, now)
    else:
        status = "running"
    _set_proxy(db, settings, status, error)
    return True


# DNS


def dns_due(row: ServerDomain, now: datetime) -> bool:
    checked = _utc(row.last_checked_at)
    if checked is None:
        return True
    created = _utc(row.created_at) or now
    every = DNS_FAST_SECONDS if now - created < DNS_FAST_WINDOW else DNS_SLOW_SECONDS
    return (now - checked).total_seconds() >= every


async def check_domain(
    db: Session,
    row: ServerDomain,
    resolve: web_domains.Resolver | None = None,
) -> web_domains.DnsResult | None:
    """Checks one pending domain and moves it on when DNS is right. None when the node
    has no web address (web hosting off)."""
    server = db.get(Server, row.server_id)
    settings = db.get(NodeWebSettings, server.node_id) if server else None
    if server is None or not web_ready(settings):
        return None
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(
                web_domains.check_dns,
                row.domain,
                settings.web_ipv4,
                settings.web_ipv6,
                resolve or web_domains.system_resolver,
            ),
            DNS_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        result = web_domains.DnsResult(
            False, "lookup_failed", "The DNS lookup timed out. Try again in a few minutes."
        )
    row.last_checked_at = datetime.now(UTC)
    if result.ok:
        if row.status == "pending_dns":
            row.status = "pending_cert"
            row.verified_at = row.last_checked_at
            row.last_error = None
            mark_dirty(server.node_id)
    elif row.status == "pending_dns":
        row.last_error = result.message[:1024]
    db.commit()
    return result


async def check_pending_dns(db: Session) -> int:
    now = datetime.now(UTC)
    rows = db.scalars(
        select(ServerDomain)
        .join(Server, Server.id == ServerDomain.server_id)
        .where(ServerDomain.status == "pending_dns", Server.deleted_at.is_(None))
    ).all()
    checked = 0
    for row in rows:
        if dns_due(row, now):
            await check_domain(db, row)
            checked += 1
    return checked


# Loop


def _web_nodes(db: Session) -> list[uuid.UUID]:
    return list(db.scalars(select(NodeWebSettings.node_id)))


async def tick(db: Session, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    await check_pending_dns(db)
    for node_id in _web_nodes(db):
        if not registry.is_connected(node_id):
            continue
        if due_for_apply(node_id, now):
            await apply_node(db, node_id, now)
        settings = db.get(NodeWebSettings, node_id)
        if web_ready(settings) and state.node(node_id).next_status <= now:
            await poll_status(db, node_id, now)
    warn_expiring(db)


async def loop() -> None:
    from app.db import get_engine

    while True:
        try:
            with Session(get_engine(), expire_on_commit=False) as db:
                await tick(db)
        except Exception:
            log.exception("web sync tick failed")
        await asyncio.sleep(LOOP_SECONDS)
