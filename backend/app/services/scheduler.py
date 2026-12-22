"""Scheduler: starts due schedules. Runs as a background task in the panel process."""

import asyncio
import contextlib
import logging
import os
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Schedule
from app.services import auto_restart, ddos_store, server_state
from app.services.schedule_runner import open_session, run_in_background
from app.services.schedules import build_expression, next_run

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 30
# A date that is overdue for longer (panel was off) is not made up.
GRACE = timedelta(seconds=120)


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def tick(db: Session, now: datetime, launch: Callable[[uuid.UUID], None]) -> list[uuid.UUID]:
    """Starts all due schedules and sets their next date. Returns the IDs."""
    rows = db.scalars(
        select(Schedule).where(Schedule.enabled.is_(True), Schedule.next_run_at.is_not(None))
    ).all()
    started: list[uuid.UUID] = []
    for row in rows:
        due = _utc(row.next_run_at)
        if due > now:
            continue
        try:
            expression = build_expression(
                row.cron_minute,
                row.cron_hour,
                row.cron_day_of_month,
                row.cron_month,
                row.cron_day_of_week,
            )
        except ValueError:
            row.next_run_at = None
            db.commit()
            log.warning("schedule %s has an invalid cron expression", row.id)
            continue
        # Save the next date first, then start: no double run.
        row.next_run_at = next_run(expression, now)
        db.commit()
        if now - due <= GRACE:
            launch(row.id)
            started.append(row.id)
    return started


async def scheduler_loop() -> None:
    while True:
        try:
            with open_session() as db:
                tick(db, datetime.now(UTC), lambda sid: run_in_background(sid, "schedule"))
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(INTERVAL_SECONDS)


def _seed_eggs_if_empty() -> None:
    """Fresh installation: create the bundled eggs as long as the table is empty.

    Also fills in the bundled card background for eggs that have none decided yet,
    so eggs from before the update get their motif without manual work.
    """
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from app import seed_eggs
    from app.db import get_engine
    from app.models import Egg

    try:
        with Session(get_engine()) as db:
            if db.scalar(select(func.count()).select_from(Egg)) == 0:
                seed_eggs.seed(db)
    except Exception:  # noqa: BLE001 - a seed error must not stop the start
        logging.getLogger(__name__).exception("egg seed failed")
    try:
        from app.services import card_backgrounds

        with Session(get_engine()) as db:
            card_backgrounds.apply_egg_defaults(db)
    except Exception:  # noqa: BLE001 - a missing motif must not stop the start
        logging.getLogger(__name__).exception("card background defaults failed")


def _reset_installs() -> None:
    with open_session() as db:
        server_state.reset_interrupted_installs(db)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    tasks: list[asyncio.Task[None]] = []
    if os.environ.get("EPICWING_SCHEDULER", "1") == "1":
        await asyncio.to_thread(_seed_eggs_if_empty)
        from app.services import node_transfer

        await asyncio.to_thread(node_transfer.reset_interrupted)
        await asyncio.to_thread(_reset_installs)
        tasks.append(asyncio.create_task(scheduler_loop()))
        tasks.append(asyncio.create_task(auto_restart.loop()))
        from app.services import deleted_servers

        tasks.append(asyncio.create_task(deleted_servers.loop()))
        from app.api.backups import remote_loop

        tasks.append(asyncio.create_task(remote_loop()))
        tasks.append(asyncio.create_task(ddos_store.store_loop(ddos_store.load())))
        from app.services import web_sync

        tasks.append(asyncio.create_task(web_sync.loop()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
