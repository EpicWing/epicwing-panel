"""Scheduled backups replace the oldest unlocked one when the limit is reached."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api import backups as backups_api
from app.models import AuditLog, Server
from app.services import s3
from tests import test_backup_remote as remote
from tests import test_server_backups as base
from tests.test_server_backups import _add, _rows, _set

server = base.server
broker = base.broker
ready = base.ready
storage = remote.storage

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _old(db_session, server, name, day, **values):
    values = {"status": "ok", **values}
    return _add(db_session, server, name=name, created_at=T0 + timedelta(days=day), **values)


def _scheduled(db_session, server):
    row = db_session.get(Server, uuid.UUID(server.id))
    return asyncio.run(backups_api.perform_backup(db_session, row, "new", "", False, None))


def _finish(client, server, broker, state="ok"):
    broker.data["backup.status"] = {"state": state, "size": 10, "sha256": "a" * 64}
    response = client.get(server.url + "/backups", headers=server.headers)
    assert response.status_code == 200, response.text
    return {item["name"] for item in response.json()["items"]}


def _deleted(broker):
    return [params["id"] for action, params in broker.calls if action == "backup.delete"]


def test_the_oldest_goes_after_the_new_one_is_finished(client, db_session, ready, broker):
    oldest = _old(db_session, ready, "one", 1)
    _old(db_session, ready, "two", 2)
    _scheduled(db_session, ready)
    assert _deleted(broker) == [] and len(_rows(db_session)) == 3
    assert _finish(client, ready, broker) == {"two", "new"}
    assert _deleted(broker) == [oldest]
    entry = db_session.scalar(select(AuditLog).where(AuditLog.action == "server.backup.rotate"))
    assert entry.details["backup"] == "one"


def test_a_failed_backup_costs_no_old_one(client, db_session, ready, broker):
    _old(db_session, ready, "one", 1)
    _old(db_session, ready, "two", 2)
    _scheduled(db_session, ready)
    assert _finish(client, ready, broker, "failed") == {"one", "two", "new"}
    assert _deleted(broker) == []


def test_locked_backups_stay(client, db_session, ready, broker):
    _old(db_session, ready, "one", 1, is_locked=True)
    _old(db_session, ready, "two", 2)
    _scheduled(db_session, ready)
    assert _finish(client, ready, broker) == {"one", "new"}


def test_only_locked_backups_refuse_a_new_one(db_session, ready, broker):
    _old(db_session, ready, "one", 1, is_locked=True)
    _old(db_session, ready, "two", 2, is_locked=True)
    with pytest.raises(HTTPException) as error:
        _scheduled(db_session, ready)
    assert error.value.status_code == 409 and "no backup can be replaced" in error.value.detail
    assert broker.calls == [] and len(_rows(db_session)) == 2


def test_below_the_limit_nothing_is_deleted(client, db_session, ready, broker):
    _old(db_session, ready, "one", 1)
    _scheduled(db_session, ready)
    assert _finish(client, ready, broker) == {"one", "new"}


def test_a_manual_backup_never_replaces_one(client, db_session, ready, broker, user):
    _old(db_session, ready, "one", 1)
    _old(db_session, ready, "two", 2)
    assert base._create(client, ready).status_code == 409
    # Also not when the limit was lowered while it was running.
    _add(db_session, ready, name="manual", status="running", created_by=user.id)
    assert _finish(client, ready, broker) == {"one", "two", "manual"}


def test_a_lowered_limit_does_not_delete_everything_at_once(client, db_session, ready, broker):
    for day in range(1, 7):
        _old(db_session, ready, f"b{day}", day)
    _set(db_session, ready, backup_limit=1)
    _scheduled(db_session, ready)
    assert _finish(client, ready, broker) == {"b3", "b4", "b5", "b6", "new"}


def test_a_refused_delete_is_repeated_by_the_next_one(client, db_session, ready, broker):
    _old(db_session, ready, "one", 1)
    _old(db_session, ready, "two", 2)
    _scheduled(db_session, ready)
    broker.errors["backup.delete"] = "disk error"
    assert _finish(client, ready, broker) == {"one", "two", "new"}
    broker.errors.clear()
    _scheduled(db_session, ready)
    assert _finish(client, ready, broker) == {"new"}
    assert len(_rows(db_session)) == 2


def test_the_cloud_copy_goes_too(client, db_session, ready, broker, storage):
    _old(db_session, ready, "one", 1, local=False, remote_state="ok", remote_key="old-key")
    _old(db_session, ready, "busy", 0, remote_state="uploading", remote_key="k")
    _scheduled(db_session, ready)
    row = next(r for r in _rows(db_session) if r.name == "new")
    server_row = db_session.get(Server, row.server_id)
    broker.data["backup.status"] = {"state": "ok", "size": 10, "sha256": "a" * 64}
    asyncio.run(backups_api._refresh(db_session, server_row, row))
    assert ("delete", "old-key") in storage
    assert {r.name for r in _rows(db_session)} == {"busy", "new"}
    # The upload of the new one starts after that.
    assert storage[-1] == "create" and s3.load_config(db_session).ready
