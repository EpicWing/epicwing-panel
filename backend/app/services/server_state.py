"""Turn state messages of an agent into the status of the servers."""

import time
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agentlink.protocol import StateFrame
from app.models import Server
from app.models.egg import Egg
from app.services import auto_restart
from app.services.startup_ready import done_texts

# Removals the panel asked for itself, for example to recreate the container on a
# start. Their "removed" event can arrive after the status is already "starting" and
# must not turn the server into an error. The panel runs as one process.
OWN_REMOVAL_SECONDS = 60
_own_removals: dict[str, float] = {}


def expect_removal(name: str) -> None:
    """Called right before the panel removes a container itself."""
    _own_removals[name] = time.monotonic()


def _is_own_removal(name: str) -> bool:
    at = _own_removals.pop(name, None)
    return at is not None and time.monotonic() - at < OWN_REMOVAL_SECONDS


def reset_interrupted_installs(db: Session) -> None:
    """After a restart of the panel nothing waits for an installation any more. Without
    this the server would stay "installing" and could not even be deleted."""
    for server in db.scalars(select(Server).where(Server.status == "installing")):
        server.status = "error"
        server.last_error = "The panel restarted during the installation. Install it again."
    db.commit()


def next_status(
    status: str, state: str, exit_code: int | None, hold: bool = False
) -> tuple[str | None, str | None]:
    """Returns (new status, error message). Status None means: no change."""
    if state == "running":
        if hold:
            # The egg reports ready through the console: until then it stays "starting".
            return ("starting", None) if status in {"offline", "error"} else (None, None)
        return ("running", None) if status in {"offline", "starting", "error"} else (None, None)
    if state == "exited":
        if status == "stopping":
            return "offline", None
        if status in {"running", "starting"}:
            if exit_code in (0, None):
                return "offline", None
            if exit_code in (126, 127):
                # The start command is missing or cannot be run: usually the
                # server files are missing (empty or incomplete installation).
                return "error", (
                    "The server stopped right after starting: the startup command was not found. "
                    "The server files may be missing. Try reinstalling the server."
                )
            return "error", f"The container exited with code {exit_code}."
        return None, None
    if state == "created":
        return ("offline", None) if status in {"running", "starting"} else (None, None)
    if state == "removed" and status in {"running", "starting", "stopping"}:
        return "error", "The container was removed."
    return None, None


def apply_state(db: Session, node_id: uuid.UUID, frame: StateFrame) -> str | None:
    """Takes over a message. Returns the new status, None without a change."""
    new_status: str | None = None
    try:
        server_id = uuid.UUID(frame.name)
    except ValueError:
        server_id = None
    if server_id is not None and frame.state == "removed" and _is_own_removal(frame.name):
        server_id = None
    if server_id is not None:
        # populate_existing: this session lives long, other requests change the status.
        server = db.scalar(
            select(Server).where(Server.id == server_id).execution_options(populate_existing=True)
        )
        if server is not None and server.node_id == node_id:
            egg = db.get(Egg, server.egg_id)
            hold = bool(egg and done_texts(egg.config))
            previous = server.status
            new_status, error = next_status(previous, frame.state, frame.exit_code, hold)
            if new_status is not None:
                server.status = new_status
                server.last_error = error
                if frame.state == "exited":
                    auto_restart.plan(
                        db, server, previous, frame.exit_code, egg.stop_command if egg else ""
                    )
                    new_status = server.status
    db.commit()
    return new_status
