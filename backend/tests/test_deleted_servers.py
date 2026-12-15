import asyncio
import importlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.agentlink.protocol import CommandResult
from app.config import get_settings
from app.models import Allocation, AuditLog, Server
from app.security.server_access import effective_permissions
from app.services import deleted_servers
from app.services.node_limits import allocated
from tests.test_servers import _post, env  # noqa: F401


class Agent:
    def __init__(self):
        self.actions = []

    async def send(self, node_id, action, params, timeout=90):
        self.actions.append(action)
        return CommandResult(type="result", id="x", ok=True, error=None, data={})


@pytest.fixture
def agent(monkeypatch):
    agent = Agent()
    monkeypatch.setattr(importlib.import_module("app.api.servers"), "broker", agent)
    return agent


@pytest.fixture
def server(client, env, db_session, agent):  # noqa: F811
    row = db_session.get(Server, uuid.UUID(_post(client, env).json()["id"]))
    row.status = "offline"
    db_session.commit()
    return row


def _delete(client, env, server):  # noqa: F811
    response = client.delete(f"/api/servers/{server.id}", headers=env.headers)
    assert response.status_code == 204, response.text


def test_deleted_server_is_hidden_and_keeps_its_port(client, env, server, db_session, user):  # noqa: F811
    _delete(client, env, server)
    assert client.get("/api/servers").json() == []
    assert client.get(f"/api/servers/{server.id}").status_code == 404
    start = client.post(
        f"/api/servers/{server.id}/power", json={"action": "start"}, headers=env.headers
    )
    assert start.status_code == 404
    assert effective_permissions(db_session, user, [server])[server.id] == set()
    assert allocated(db_session, server.node_id) == (0, 0)

    [entry] = client.get("/api/deleted-servers").json()
    assert entry["id"] == str(server.id)
    assert entry["name"] == "Web 1"
    left = datetime.fromisoformat(entry["purge_at"]) - datetime.fromisoformat(entry["deleted_at"])
    assert left == timedelta(days=7)

    rows = client.get(f"/api/nodes/{env.node_id}/allocations").json()
    assert rows[0]["server_name"] == "Web 1 (deleted)"
    assert _post(client, env).status_code == 409


def test_restore_brings_the_server_back(client, env, server, agent):  # noqa: F811
    _delete(client, env, server)
    url = f"/api/deleted-servers/{server.id}"
    assert client.post(f"{url}/restore", headers=env.headers).status_code == 204
    body = client.get(f"/api/servers/{server.id}").json()
    assert body["status"] == "offline"
    assert body["allocations"][0]["port"] == 25001
    assert client.get("/api/deleted-servers").json() == []
    assert client.post(f"{url}/restore", headers=env.headers).status_code == 404
    start = client.post(
        f"/api/servers/{server.id}/power", json={"action": "start"}, headers=env.headers
    )
    assert start.status_code == 200
    assert agent.actions[-2:] == ["container.create", "container.start"]


def test_restore_checks_the_limit_of_the_node(client, env, server, db_session):  # noqa: F811
    from app.models import Node

    _delete(client, env, server)
    db_session.get(Node, server.node_id).ram_limit_mb = 16
    db_session.commit()
    response = client.post(f"/api/deleted-servers/{server.id}/restore", headers=env.headers)
    assert response.status_code == 409
    assert "Not enough memory" in response.json()["detail"]


def test_purge_frees_the_port(client, env, server, db_session):  # noqa: F811
    _delete(client, env, server)
    server_id = server.id
    assert (
        client.delete(f"/api/deleted-servers/{server_id}", headers=env.headers).status_code == 204
    )
    assert db_session.get(Server, server_id) is None
    assert db_session.scalar(select(Allocation).where(Allocation.server_id.is_not(None))) is None
    actions = [a.action for a in db_session.scalars(select(AuditLog))]
    assert actions.count("server.delete") == 1
    assert actions.count("server.purge") == 1


def test_a_server_that_is_not_deleted_cannot_be_purged(client, env, server):  # noqa: F811
    response = client.delete(f"/api/deleted-servers/{server.id}", headers=env.headers)
    assert response.status_code == 404
    assert client.get(f"/api/servers/{server.id}").status_code == 200


def test_only_people_who_may_delete_see_deleted_servers(
    client,
    env,  # noqa: F811
    server,
    db_session,
    user,
):
    from app.models import User
    from app.models.server import ServerMember

    _delete(client, env, server)
    other = User(email="other@example.com", password_hash="x")
    db_session.add(other)
    db_session.flush()
    server.owner_id = other.id
    db_session.add(ServerMember(server_id=server.id, user_id=user.id))
    user.is_admin = False
    db_session.commit()
    assert client.get("/api/deleted-servers").json() == []
    url = f"/api/deleted-servers/{server.id}"
    assert client.post(f"{url}/restore", headers=env.headers).status_code == 404
    assert client.delete(url, headers=env.headers).status_code == 404


def test_automatic_purge_waits_for_the_retention(client, env, server, db_session):  # noqa: F811
    _delete(client, env, server)
    server_id = server.id
    now = datetime.now(UTC)
    assert asyncio.run(deleted_servers.purge_due(db_session, now + timedelta(days=6))) == 0
    assert asyncio.run(deleted_servers.purge_due(db_session, now + timedelta(days=8))) == 1
    db_session.expire_all()
    assert db_session.get(Server, server_id) is None


def test_retention_zero_deletes_at_once(client, env, server, db_session, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "epicwing_deleted_server_days", 0)
    server_id = server.id
    _delete(client, env, server)
    db_session.expire_all()
    assert db_session.get(Server, server_id) is None
