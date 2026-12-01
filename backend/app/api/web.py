"""Web hosting: domains of a server and the web settings of a node."""

import uuid
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agentlink.registry import registry
from app.config import get_settings
from app.db import get_db
from app.models import Allocation, Egg, Node, NodeWebSettings, Server, ServerDomain
from app.schemas.web import (
    DnsCheckOut,
    DomainCreate,
    DomainList,
    DomainOut,
    NodeWebOut,
    NodeWebUpdate,
)
from app.security.permissions import AdminAuth
from app.security.server_access import ServerAccess, ServerPermission, server_access
from app.services import audit, web_sync
from app.services.web import (
    agent_supports_web,
    domain_count,
    egg_web_config,
    egg_web_port,
    node_settings,
    web_ready,
)
from app.services.web_domains import display_name

router = APIRouter(prefix="/servers", tags=["domains"])
node_router = APIRouter(prefix="/nodes", tags=["nodes"])

DbSession = Annotated[Session, Depends(get_db)]
DomainsManage = Annotated[ServerAccess, Depends(server_access(ServerPermission.DOMAINS_MANAGE))]

# A manual DNS check is possible at most this often per domain.
CHECK_COOLDOWN_SECONDS = 10

REASONS = {
    "pending_dns": "Waiting until the domain points to this node.",
    "pending_cert": "The domain points to this node. Waiting for the certificate.",
    "active": None,
    "error": (
        "The certificate could not be issued or renewed. "
        "Check that the domain still points to this node."
    ),
    "disabled": "Web hosting is turned off on this node.",
}


def _conflict(message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, message)


def _limit() -> int:
    return get_settings().epicwing_web_domains_per_server


def _out(row: ServerDomain, admin: bool) -> DomainOut:
    reason = REASONS.get(row.status)
    # DNS messages are written by the panel and safe to show. Errors of the proxy
    # (Let's Encrypt, Docker) are raw text and only for administrators.
    if row.status == "pending_dns" and row.last_error:
        reason = row.last_error
    technical = row.last_error if admin and row.status in ("pending_cert", "error") else None
    return DomainOut(
        id=row.id,
        domain=row.domain,
        display_name=display_name(row.domain),
        target_port=row.target_port,
        redirect_http=row.redirect_http,
        redirect_to=row.redirect_to,
        status=row.status,
        reason=reason,
        verified_at=row.verified_at,
        cert_not_after=row.cert_not_after,
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
        technical=technical,
    )


def _row(db: Session, server_id: uuid.UUID, domain_id: uuid.UUID) -> ServerDomain:
    row = db.get(ServerDomain, domain_id)
    if row is None or row.server_id != server_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Domain not found.")
    return row


def _reserved_hosts(db: Session) -> set[str]:
    """Names of the panel and the nodes. Nobody may route them to a server."""
    hosts = {fqdn.lower() for fqdn in db.scalars(select(Node.fqdn)) if fqdn}
    panel = urlsplit(get_settings().epicwing_public_url.strip()).hostname
    if panel:
        hosts.add(panel.lower())
    return hosts


def _default_port(db: Session, server: Server) -> int:
    port = egg_web_port(db.get(Egg, server.egg_id))
    if port:
        return port
    primary = db.scalar(
        select(Allocation.port)
        .where(Allocation.server_id == server.id)
        .order_by(Allocation.is_primary.desc(), Allocation.port)
        .limit(1)
    )
    return primary or 80


@router.get("/{server_id}/domains", response_model=DomainList)
def list_domains(server_id: uuid.UUID, access: DomainsManage, db: DbSession) -> DomainList:
    rows = db.scalars(
        select(ServerDomain)
        .where(ServerDomain.server_id == access.server.id)
        .order_by(ServerDomain.created_at, ServerDomain.domain)
    ).all()
    settings = node_settings(db, access.server.node_id)
    ready = web_ready(settings)
    return DomainList(
        limit=_limit(),
        ipv4=settings.web_ipv4 if ready else None,
        ipv6=settings.web_ipv6 if ready else None,
        web_available=ready,
        items=[_out(row, access.is_admin) for row in rows],
    )


@router.post("/{server_id}/domains", response_model=DomainOut, status_code=status.HTTP_201_CREATED)
async def add_domain(
    server_id: uuid.UUID,
    body: DomainCreate,
    request: Request,
    access: DomainsManage,
    db: DbSession,
) -> DomainOut:
    server = access.server
    if not body.redirect_http:
        raise HTTPException(
            422,
            "HTTP is always redirected to HTTPS, turning this off is not supported yet.",
        )
    if body.redirect_to is not None:
        raise HTTPException(
            422,
            "Redirects to another domain are not supported yet.",
        )
    if not web_ready(node_settings(db, server.node_id)):
        raise _conflict("Web hosting is not available on the node of this server.")
    if domain_count(db, server.id) >= _limit():
        raise _conflict("This server reached its domain limit.")
    if body.domain in _reserved_hosts(db):
        raise _conflict("This domain belongs to the panel or a node and cannot be used.")
    if db.scalar(select(ServerDomain.id).where(ServerDomain.domain == body.domain)):
        raise _conflict("This domain is already in use.")
    was_web = (
        egg_web_config(db.get(Egg, server.egg_id)) is not None or domain_count(db, server.id) > 0
    )
    row = ServerDomain(
        server_id=server.id,
        domain=body.domain,
        target_port=body.target_port or _default_port(db, server),
        redirect_http=True,
        status="pending_dns",
        created_by=access.user.id,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise _conflict("This domain is already in use.") from exc
    audit.record(
        db,
        "server.domain.create",
        actor_id=access.user.id,
        target_type="server",
        target_id=str(server.id),
        ip=audit.client_ip(request),
        details={"domain": row.domain, "port": row.target_port, "web_before": was_web},
    )
    # First check right away, so the user sees at once what is missing.
    await web_sync.check_domain(db, row)
    db.refresh(row)
    out = _out(row, access.is_admin)
    out.restart_required = not was_web and server.status not in ("new", "installing")
    return out


@router.post("/{server_id}/domains/{domain_id}/check", response_model=DnsCheckOut)
async def check_domain(
    server_id: uuid.UUID, domain_id: uuid.UUID, access: DomainsManage, db: DbSession
) -> DnsCheckOut:
    row = _row(db, access.server.id, domain_id)
    checked = row.last_checked_at
    if checked is not None:
        checked = checked if checked.tzinfo else checked.replace(tzinfo=UTC)
        if (datetime.now(UTC) - checked).total_seconds() < CHECK_COOLDOWN_SECONDS:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, "Wait a few seconds before checking again."
            )
    result = await web_sync.check_domain(db, row)
    if result is None:
        raise _conflict("Web hosting is not available on the node of this server.")
    db.refresh(row)
    return DnsCheckOut(
        ok=result.ok,
        code=result.code,
        message=result.message,
        a=list(result.a),
        aaaa=list(result.aaaa),
        domain=_out(row, access.is_admin),
    )


@router.delete("/{server_id}/domains/{domain_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_domain(
    server_id: uuid.UUID,
    domain_id: uuid.UUID,
    request: Request,
    access: DomainsManage,
    db: DbSession,
) -> None:
    row = _row(db, access.server.id, domain_id)
    name, proxied = row.domain, row.status in web_sync.PROXIED
    db.delete(row)
    db.commit()
    if proxied:
        web_sync.mark_dirty(access.server.node_id)
    audit.record(
        db,
        "server.domain.delete",
        actor_id=access.user.id,
        target_type="server",
        target_id=str(access.server.id),
        ip=audit.client_ip(request),
        details={"domain": name},
    )


# Node settings, administrators only


def _node(db: Session, node_id: uuid.UUID) -> Node:
    node = db.get(Node, node_id)
    if node is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node not found.")
    return node


def _node_domains(db: Session, node_id: uuid.UUID):
    return (
        select(ServerDomain.id)
        .join(Server, Server.id == ServerDomain.server_id)
        .where(Server.node_id == node_id)
    )


def _node_out(db: Session, node: Node) -> NodeWebOut:
    settings = node_settings(db, node.id) or NodeWebSettings(
        node_id=node.id, web_enabled=False, acme_ca="production"
    )
    count = len(db.scalars(_node_domains(db, node.id)).all())
    return NodeWebOut(
        node_id=node.id,
        web_enabled=bool(settings.web_enabled),
        web_ipv4=settings.web_ipv4,
        web_ipv6=settings.web_ipv6,
        acme_email=settings.acme_email,
        acme_ca=settings.acme_ca or "production",
        proxy_status=settings.proxy_status,
        proxy_message=web_sync.PROXY_STATUS_MESSAGES.get(settings.proxy_status or ""),
        proxy_version=settings.proxy_version,
        proxy_last_sync_at=settings.proxy_last_sync_at,
        proxy_last_error=settings.proxy_last_error,
        agent_supports_web=agent_supports_web(node.agent_version),
        domains=count,
    )


def _set_domain_status(db: Session, node_id: uuid.UUID, old: tuple[str, ...], new: str) -> int:
    result = db.execute(
        update(ServerDomain)
        .where(ServerDomain.id.in_(_node_domains(db, node_id)), ServerDomain.status.in_(old))
        .values(status=new, last_error=None, last_checked_at=None)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


@node_router.get("/{node_id}/web", response_model=NodeWebOut)
def get_node_web(node_id: uuid.UUID, _auth: AdminAuth, db: DbSession) -> NodeWebOut:
    return _node_out(db, _node(db, node_id))


@node_router.put("/{node_id}/web", response_model=NodeWebOut)
def update_node_web(
    node_id: uuid.UUID, body: NodeWebUpdate, request: Request, auth: AdminAuth, db: DbSession
) -> NodeWebOut:
    node = _node(db, node_id)
    settings = node_settings(db, node.id)
    if settings is None:
        settings = NodeWebSettings(node_id=node.id, web_enabled=False, acme_ca="production")
        db.add(settings)
    was_ready = web_ready(settings)
    address_changed = (settings.web_ipv4, settings.web_ipv6) != (body.web_ipv4, body.web_ipv6)
    settings.web_enabled = body.web_enabled
    settings.web_ipv4 = body.web_ipv4
    settings.web_ipv6 = body.web_ipv6
    settings.acme_email = body.acme_email
    settings.acme_ca = body.acme_ca
    db.flush()
    if not body.web_enabled:
        _set_domain_status(
            db, node.id, ("pending_dns", "pending_cert", "active", "error"), "disabled"
        )
    elif not was_ready:
        _set_domain_status(db, node.id, ("disabled",), "pending_dns")
    elif address_changed:
        # The records must point to the new address before the proxy gets them again.
        _set_domain_status(db, node.id, ("pending_cert", "active", "error"), "pending_dns")
    db.commit()
    web_sync.mark_dirty(node.id)
    audit.record(
        db,
        "node.web.update",
        actor_id=auth.user.id,
        target_type="node",
        target_id=str(node.id),
        ip=audit.client_ip(request),
        details={
            "web_enabled": body.web_enabled,
            "web_ipv4": body.web_ipv4,
            "web_ipv6": body.web_ipv6,
            "acme_ca": body.acme_ca,
        },
    )
    return _node_out(db, node)


@node_router.post("/{node_id}/web/sync", response_model=NodeWebOut)
async def sync_node_web(node_id: uuid.UUID, _auth: AdminAuth, db: DbSession) -> NodeWebOut:
    """Sends the domains now and reads the proxy state, without waiting for the loop."""
    node = _node(db, node_id)
    if node_settings(db, node.id) is None:
        raise _conflict("Web hosting was never set up on this node.")
    if not registry.is_connected(node.id):
        raise _conflict("The node is offline.")
    web_sync.on_agent_connected(node.id)
    await web_sync.apply_node(db, node.id)
    if web_ready(node_settings(db, node.id)):
        await web_sync.poll_status(db, node.id)
    db.refresh(node)
    return _node_out(db, node)
