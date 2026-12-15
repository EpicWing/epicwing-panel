"""Moving several servers to another node at once."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Node, Server
from app.security.permissions import Permission, require
from app.security.sessions import AuthContext
from app.services import audit, bulk_transfer

router = APIRouter(prefix="/server-moves", tags=["node-transfer"])

DbSession = Annotated[Session, Depends(get_db)]
# The same permission that makes someone an admin of all servers.
ManageServers = Annotated[AuthContext, Depends(require(Permission.PROJECTS_MANAGE))]


class MoveStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    node_id: uuid.UUID
    # Running servers are stopped, moved and started again.
    stop_running: bool = False
    # Backups that only exist on the old node cannot come along.
    delete_local_backups: bool = False


@router.get("/targets")
def move_targets(_auth: ManageServers, db: DbSession) -> list[dict[str, Any]]:
    nodes = db.scalars(select(Node).order_by(Node.name)).all()
    return [{"id": str(n.id), "name": n.name, "status": n.status} for n in nodes]


@router.get("")
def move_status(_auth: ManageServers) -> dict[str, Any] | None:
    """The running list, or the last one since the panel started."""
    batch = bulk_transfer.current()
    return batch.public() if batch else None


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_moves(
    body: MoveStart, request: Request, auth: ManageServers, db: DbSession
) -> dict[str, Any]:
    running = bulk_transfer.current()
    if running is not None and running.running:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Servers are already being moved. Wait until that is done."
        )
    node = db.get(Node, body.node_id)
    if node is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node not found.")
    wanted = list(dict.fromkeys(body.server_ids))
    found = {
        server.id: server
        for server in db.scalars(
            select(Server).where(Server.id.in_(wanted), Server.deleted_at.is_(None))
        )
    }
    if len(found) != len(wanted):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Server not found.")
    batch = bulk_transfer.Batch(
        node_id=node.id,
        node_name=node.name,
        actor_id=auth.user.id,
        ip=audit.client_ip(request),
        stop_running=body.stop_running,
        delete_local_backups=body.delete_local_backups,
        items=[bulk_transfer.Item(sid, found[sid].name) for sid in wanted],
    )
    bulk_transfer.start(batch)
    return batch.public()


@router.post("/cancel")
def cancel_moves(_auth: ManageServers) -> dict[str, Any] | None:
    """The server that is moving right now is finished, the others stay where they are."""
    batch = bulk_transfer.current()
    if batch is None:
        return None
    if batch.running:
        batch.cancelled = True
    return batch.public()
