"""The list of deleted servers: restore them or remove them for good."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api import servers as servers_api
from app.db import get_db
from app.models import Egg, Node, Server, User
from app.security.permissions import CurrentAuth
from app.security.server_access import (
    ServerPermission,
    effective_permissions,
    visible_servers,
)
from app.security.sessions import AuthContext
from app.services import audit, deleted_servers, node_limits, web_sync
from app.services.web import domain_count

# Only with a session, like deleting itself: API keys cannot use it.
router = APIRouter(prefix="/deleted-servers", tags=["deleted-servers"])

DbSession = Annotated[Session, Depends(get_db)]


class DeletedServerOut(BaseModel):
    id: uuid.UUID
    name: str
    node_name: str
    egg_name: str
    owner_email: str
    deleted_at: datetime
    purge_at: datetime


def _allowed(db: Session, user: User, servers: list[Server]) -> list[Server]:
    """Who may delete a server may also restore it."""
    granted = effective_permissions(db, user, servers, include_deleted=True)
    return [s for s in servers if ServerPermission.SETTINGS_DELETE.value in granted[s.id]]


def _get(db: Session, auth: AuthContext, server_id: uuid.UUID) -> Server:
    server = db.get(Server, server_id, populate_existing=True)
    if server is None or server.deleted_at is None or not _allowed(db, auth.user, [server]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deleted server not found.")
    return server


@router.get("")
def list_deleted(auth: CurrentAuth, db: DbSession) -> list[DeletedServerOut]:
    query = visible_servers(db, auth.user, deleted=True).order_by(Server.deleted_at.desc())
    result = []
    for server in _allowed(db, auth.user, list(db.scalars(query))):
        node = db.get(Node, server.node_id)
        egg = db.get(Egg, server.egg_id)
        owner = db.get(User, server.owner_id)
        result.append(
            DeletedServerOut(
                id=server.id,
                name=server.name,
                node_name=node.name if node else "",
                egg_name=egg.name if egg else "",
                owner_email=owner.email if owner else "",
                deleted_at=server.deleted_at,
                purge_at=deleted_servers.purge_at(server),
            )
        )
    return result


@router.post("/{server_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
async def restore_server(
    server_id: uuid.UUID, request: Request, auth: CurrentAuth, db: DbSession
) -> None:
    """The server is back as it was, but stopped."""
    _get(db, auth, server_id)
    async with servers_api._exclusive(server_id):
        server = _get(db, auth, server_id)
        node = db.get(Node, server.node_id)
        if node is not None:
            # 0 is unlimited and was allowed when the server was created.
            node_limits.check_fits(
                db,
                node,
                server.memory_mb,
                server.disk_mb,
                old_memory=0 if server.memory_mb == 0 else None,
                old_disk=0 if server.disk_mb == 0 else None,
            )
        server.deleted_at = None
        server.status = "offline"
        server.last_error = None
        db.commit()
        if domain_count(db, server.id) > 0:
            web_sync.mark_dirty(server.node_id)
    audit.record(
        db,
        "server.restore",
        actor_id=auth.user.id,
        target_type="server",
        target_id=str(server_id),
        ip=audit.client_ip(request),
        details={"name": server.name},
    )


@router.delete("/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def purge_server(
    server_id: uuid.UUID, request: Request, auth: CurrentAuth, db: DbSession
) -> None:
    """Removes the server for good before its time is over."""
    _get(db, auth, server_id)
    async with servers_api._exclusive(server_id):
        server = _get(db, auth, server_id)
        name = server.name
        await deleted_servers.purge(db, server)
    audit.record(
        db,
        "server.purge",
        actor_id=auth.user.id,
        target_type="server",
        target_id=str(server_id),
        ip=audit.client_ip(request),
        details={"name": name, "automatic": False},
    )
