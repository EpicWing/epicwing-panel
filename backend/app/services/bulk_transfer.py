"""Moving several servers to another node, one after the other.

The list lives in memory like the single transfers. After a restart of the panel it is
gone, and every server is either still on the old node or already on the new one.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Allocation, Node, Server
from app.services import node_transfer

log = logging.getLogger(__name__)

POLL_SECONDS = 1.0
ONLINE = ("running", "starting")
OPEN = ("waiting", "stopping", "moving", "starting")


@dataclass
class Item:
    server_id: uuid.UUID
    name: str
    # waiting, stopping, moving, starting, done, failed or cancelled
    state: str = "waiting"
    error: str | None = None
    # Something to do by hand after a successful move.
    note: str | None = None

    def public(self) -> dict[str, Any]:
        job = node_transfer.job_for(self.server_id) if self.state == "moving" else None
        return {
            "server_id": str(self.server_id),
            "name": self.name,
            "state": self.state,
            "error": self.error,
            "note": self.note,
            "step": job.step if job else None,
            "progress": job.progress() if job else None,
        }


@dataclass
class Batch:
    node_id: uuid.UUID
    node_name: str
    actor_id: uuid.UUID
    ip: str | None
    stop_running: bool
    delete_local_backups: bool
    items: list[Item] = field(default_factory=list)
    cancelled: bool = False

    @property
    def running(self) -> bool:
        return any(item.state in OPEN for item in self.items)

    def public(self) -> dict[str, Any]:
        return {
            "node_id": str(self.node_id),
            "node_name": self.node_name,
            "running": self.running,
            "cancelled": self.cancelled,
            "items": [item.public() for item in self.items],
        }


class MoveError(Exception):
    """This server was not moved. The message is shown to the admin."""


# Only the latest list. One list at a time keeps the load on the nodes and the panel low.
_current: Batch | None = None
_tasks: set[asyncio.Task[None]] = set()


def current() -> Batch | None:
    return _current


def is_queued(server_id: uuid.UUID) -> bool:
    """True while the list still has to work on the server."""
    return _current is not None and any(
        item.server_id == server_id and item.state in OPEN for item in _current.items
    )


def pick_port(db: Session, server_id: uuid.UUID, node_id: uuid.UUID) -> Allocation | None:
    """A free port on the node. The same port number as before if possible."""
    old = db.scalar(
        select(Allocation.port)
        .where(Allocation.server_id == server_id)
        .order_by(Allocation.is_primary.desc())
        .limit(1)
    )
    free = select(Allocation).where(Allocation.node_id == node_id, Allocation.server_id.is_(None))
    same = db.scalar(free.where(Allocation.port == old).order_by(Allocation.ip).limit(1))
    return same or db.scalar(free.order_by(Allocation.port, Allocation.ip).limit(1))


async def _move(batch: Batch, item: Item) -> None:
    # Import late: the endpoints use this module.
    from app.api.node_transfer import TRANSFER_FROM, begin_transfer, check_transfer
    from app.api.servers import perform_power

    with node_transfer.open_session() as db:
        server = db.get(Server, item.server_id)
        node = db.get(Node, batch.node_id)
        if server is None or server.deleted_at is not None or node is None:
            raise MoveError("The server or the node no longer exists.")
        allocation = pick_port(db, server.id, node.id)
        if allocation is None:
            raise MoveError("The new node has no free port.")
        # Check everything before a running server is stopped.
        check_transfer(db, server, node, allocation, batch.delete_local_backups)
        was_online = server.status in ONLINE
        if was_online and not batch.stop_running:
            raise MoveError("The server is running. Stop it first.")
        if not was_online and server.status not in TRANSFER_FROM:
            raise MoveError(f"Not possible while the server is {server.status}.")
        ports = db.scalar(
            select(func.count()).select_from(Allocation).where(Allocation.server_id == server.id)
        )
        extra_ports = max((ports or 0) - 1, 0)
        if was_online:
            item.state = "stopping"
            await perform_power(db, server, "stop")

        moved = False
        error = "The transfer failed."
        try:
            item.state = "moving"
            job = await begin_transfer(
                db,
                server,
                node,
                allocation,
                batch.delete_local_backups,
                batch.actor_id,
                batch.ip,
            )
            while node_transfer.is_running(server.id):
                await asyncio.sleep(POLL_SECONDS)
            moved = job.step == "done"
            error = job.error or error
        except HTTPException as exc:
            error = str(exc.detail)

        db.refresh(server)
        if moved and extra_ports:
            item.note = f"Add {extra_ports} more port(s) on the new node" + (
                ", then start the server." if was_online else "."
            )
        elif was_online:
            # Also after a failed move: the server then runs on the old node again.
            item.state = "starting"
            try:
                await perform_power(db, server, "start")
            except HTTPException as exc:
                item.note = f"The server could not be started again: {exc.detail}"
        if not moved:
            raise MoveError(error)


async def run(batch: Batch) -> None:
    """Moves all servers of the list. Never raises, the result is in the items."""
    for item in batch.items:
        if batch.cancelled:
            item.state = "cancelled"
            continue
        try:
            await _move(batch, item)
        except MoveError as exc:
            item.error = str(exc)
        except HTTPException as exc:
            item.error = str(exc.detail)
        except Exception:
            log.exception("moving server %s failed", item.server_id)
            item.error = "Unexpected error."
        item.state = "failed" if item.error else "done"


def start(batch: Batch) -> None:
    """Runs the list in the background."""
    global _current
    _current = batch
    task = asyncio.create_task(run(batch))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
