"""Deleted servers: they can be restored for some days, then they are removed for good."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.models import Allocation, Server
from app.services import audit, server_databases, web_sync
from app.services.web import domain_count

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 600


def retention_days() -> int:
    return get_settings().epicwing_deleted_server_days


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def purge_at(server: Server) -> datetime:
    """When the server is removed for good."""
    return _utc(server.deleted_at or datetime.now(UTC)) + timedelta(days=retention_days())


async def purge(db: Session, server: Server) -> None:
    """Removes the server for good: container, databases, ports and the entry itself.

    The files stay on the node. The caller holds the lock of the server.
    """
    # Import late: app.api.servers uses this module.
    from app.api.servers import _remove_container

    node_id = server.node_id
    had_domains = domain_count(db, server.id) > 0
    if server.status != "new":
        await _remove_container(server, skip_offline=True)
    await server_databases.drop_all(db, server.id)
    db.execute(
        update(Allocation)
        .where(Allocation.server_id == server.id)
        .values(server_id=None, is_primary=False)
    )
    db.delete(server)
    db.commit()
    db.expire_all()
    if had_domains:
        # The domains went with the server (ON DELETE CASCADE).
        web_sync.mark_dirty(node_id)


async def purge_due(db: Session, now: datetime | None = None) -> int:
    """Removes every server whose time is over. Returns how many."""
    from app.api.servers import _exclusive

    now = now or datetime.now(UTC)
    ids = db.scalars(
        select(Server.id).where(
            Server.deleted_at.is_not(None),
            Server.deleted_at <= now - timedelta(days=retention_days()),
        )
    ).all()
    removed = 0
    for server_id in ids:
        try:
            async with _exclusive(server_id):
                server = db.get(Server, server_id, populate_existing=True)
                # Restored in the meantime.
                if server is None or server.deleted_at is None:
                    continue
                name = server.name
                await purge(db, server)
        except HTTPException as exc:
            # For example the database host is not reachable. The next round tries again.
            db.rollback()
            log.warning("deleted server %s cannot be removed yet: %s", server_id, exc.detail)
            continue
        audit.record(
            db,
            "server.purge",
            target_type="server",
            target_id=str(server_id),
            details={"name": name, "automatic": True},
        )
        removed += 1
    return removed


async def loop() -> None:
    while True:
        try:
            with Session(get_engine(), expire_on_commit=False) as db:
                await purge_due(db)
        except Exception:
            log.exception("removing deleted servers failed")
        await asyncio.sleep(INTERVAL_SECONDS)
