"""Runs the tasks of a schedule one after the other (Run Now and scheduler)."""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agentlink.commands import AgentOffline
from app.agentlink.console import ConsoleError, hub, spawn
from app.api.backups import perform_backup
from app.api.servers import perform_power
from app.db import get_engine
from app.models import Schedule, ScheduleTask, Server
from app.services import audit, lifecycle
from app.services.schedules import POWER_ACTIONS

log = logging.getLogger(__name__)

ONLINE = {"running", "starting"}
# A node runs two backups at a time. Schedules often start at the same minute, so the
# others wait for their turn instead of failing.
BACKUP_BUSY = "Too many backup operations are running on this node."
BACKUP_RETRY_SECONDS = 30
BACKUP_RETRIES = 240  # two hours
# Schedules that are running in this process right now. Stops double runs.
_running: set[uuid.UUID] = set()


class TaskError(Exception):
    """A task could not be run."""


@dataclass
class RunResult:
    state: str  # ok, failed, skipped, busy, missing
    detail: str = ""


def is_running(schedule_id: uuid.UUID) -> bool:
    return schedule_id in _running


def open_session() -> Session:
    return Session(get_engine(), expire_on_commit=False)


async def _backup(
    db: Session, server: Server, ignored: str, sleep: Callable[[float], Awaitable[None]]
) -> None:
    for attempt in range(BACKUP_RETRIES + 1):
        try:
            await perform_backup(db, server, None, ignored, False, None)
            return
        except HTTPException as exc:
            if exc.detail != BACKUP_BUSY or attempt == BACKUP_RETRIES:
                raise
        await sleep(BACKUP_RETRY_SECONDS)
        db.refresh(server)
        if server.deleted_at is not None:
            raise TaskError("The server was deleted.")


async def run_task(
    db: Session,
    server: Server,
    task: ScheduleTask,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    if task.action == "power":
        if task.payload not in POWER_ACTIONS:
            raise TaskError("Unknown power action.")
        await perform_power(db, server, task.payload)
    elif task.action == "command":
        db.refresh(server)
        if server.status != "running":
            raise TaskError("The server is not running.")
        data = task.payload if task.payload.endswith("\n") else task.payload + "\n"
        try:
            await hub.send_input(server.node_id, lifecycle.container_name(server.id), data)
        except (AgentOffline, TimeoutError, ConsoleError) as exc:
            raise TaskError(str(exc) or type(exc).__name__) from None
    elif task.action == "backup":
        await _backup(db, server, task.payload, sleep)
    else:
        raise TaskError("Unknown task type.")


async def run_schedule(
    db: Session,
    schedule_id: uuid.UUID,
    *,
    trigger: str = "manual",
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> RunResult:
    """trigger: 'manual' (Run Now) or 'schedule'. Only 'schedule' respects 'only if online'."""
    if schedule_id in _running:
        return RunResult("busy", "This schedule is already running.")
    _running.add(schedule_id)
    try:
        return await _run(db, schedule_id, trigger, sleep)
    finally:
        _running.discard(schedule_id)


async def _run(
    db: Session,
    schedule_id: uuid.UUID,
    trigger: str,
    sleep: Callable[[float], Awaitable[None]],
) -> RunResult:
    schedule = db.get(Schedule, schedule_id)
    if schedule is None:
        return RunResult("missing", "Schedule not found.")
    server = db.get(Server, schedule.server_id)
    if server is None:
        return RunResult("missing", "Server not found.")
    db.refresh(server)
    if server.deleted_at is not None:
        return RunResult("missing", "Server not found.")
    if trigger == "schedule" and schedule.only_when_online and server.status not in ONLINE:
        detail = f"The server is {server.status}."
        schedule.last_result = "skipped"
        schedule.last_detail = detail
        db.commit()
        return RunResult("skipped", detail)

    tasks = list(
        db.scalars(
            select(ScheduleTask)
            .where(ScheduleTask.schedule_id == schedule.id)
            .order_by(ScheduleTask.sequence)
        )
    )
    schedule.last_run_at = datetime.now(UTC)
    db.commit()

    failures: list[str] = []
    result = RunResult("ok")
    for task in tasks:
        if task.time_offset:
            await sleep(task.time_offset)
        try:
            await run_task(db, server, task, sleep)
        except (HTTPException, TaskError) as exc:
            reason = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
            failures.append(f"task {task.sequence} ({task.action}): {reason}")
            if not task.continue_on_failure:
                break
    if failures:
        result = RunResult("failed", "; ".join(failures))
    schedule.last_result = result.state
    schedule.last_detail = result.detail[:300]
    db.commit()

    audit.record(
        db,
        "server.schedule.run",
        target_type="server",
        target_id=str(server.id),
        details={
            "name": server.name,
            "schedule": schedule.name,
            "trigger": trigger,
            "result": result.state,
            "detail": result.detail[:300],
        },
    )
    return result


def run_in_background(schedule_id: uuid.UUID, trigger: str = "manual") -> None:
    """Starts the run as a background task with its own database session."""

    async def job() -> None:
        try:
            with open_session() as db:
                await run_schedule(db, schedule_id, trigger=trigger)
        except Exception:
            log.exception("schedule %s failed unexpectedly", schedule_id)

    spawn(job())
