import asyncio
import uuid

import pytest

from app.models import Allocation, Server
from app.services import bulk_transfer, node_transfer
from tests.test_node_transfer import setup  # noqa: F401


@pytest.fixture
def move(setup, client, db_session, user, monkeypatch):  # noqa: F811
    """Runs a list of one server right away and returns the item."""
    tasks = []

    def start(job):
        node_transfer._jobs[job.server_id] = job
        node_transfer._by_token[node_transfer._token_key(job.token)] = job
        tasks.append(asyncio.get_running_loop().create_task(node_transfer.run(job)))

    monkeypatch.setattr(node_transfer, "start", start)
    monkeypatch.setattr(bulk_transfer, "POLL_SECONDS", 0)
    monkeypatch.setattr(bulk_transfer, "_current", None)

    def run(**changes):
        batch = bulk_transfer.Batch(
            node_id=uuid.UUID(setup.target),
            node_name="target",
            actor_id=user.id,
            ip=None,
            stop_running=changes.pop("stop_running", True),
            delete_local_backups=False,
            items=[bulk_transfer.Item(setup.server.id, "Game")],
            **changes,
        )
        asyncio.run(bulk_transfer.run(batch))
        db_session.expire_all()
        return batch.items[0]

    return run


def test_running_server_is_stopped_moved_and_started(move, setup, db_session):  # noqa: F811
    setup.server.status = "running"
    db_session.commit()
    item = move()
    assert (item.state, item.error, item.note) == ("done", None, None)
    server = db_session.get(Server, setup.server.id)
    assert str(server.node_id) == setup.target
    assert setup.agents.actions(setup.source)[0] == "container.stop"
    assert setup.agents.actions(setup.target)[-1] == "container.start"


def test_stopped_server_stays_stopped(move, setup, db_session):  # noqa: F811
    assert move().state == "done"
    assert db_session.get(Server, setup.server.id).status == "offline"
    assert "container.start" not in setup.agents.actions()


def test_failed_move_starts_the_server_on_the_old_node(move, setup, db_session):  # noqa: F811
    setup.server.status = "running"
    db_session.commit()
    setup.agents.errors["backup.create"] = "disk full"
    item = move()
    assert (item.state, item.error) == ("failed", "disk full")
    assert str(db_session.get(Server, setup.server.id).node_id) == setup.source
    assert setup.agents.actions(setup.source)[-1] == "container.start"


def test_running_server_is_left_alone_without_permission_to_stop(
    move,
    setup,  # noqa: F811
    db_session,
):
    setup.server.status = "running"
    db_session.commit()
    item = move(stop_running=False)
    assert item.state == "failed"
    assert setup.agents.calls == []


def test_no_free_port_is_found_before_the_server_stops(move, setup, db_session):  # noqa: F811
    setup.server.status = "running"
    db_session.query(Allocation).filter(Allocation.node_id == uuid.UUID(setup.target)).delete()
    db_session.commit()
    assert move().error == "The new node has no free port."
    assert setup.agents.calls == []


def test_extra_ports_leave_the_server_stopped(move, setup, db_session):  # noqa: F811
    setup.server.status = "running"
    db_session.add(
        Allocation(
            node_id=setup.server.node_id, ip="203.0.113.45", port=25009, server_id=setup.server.id
        )
    )
    db_session.commit()
    item = move()
    assert item.state == "done"
    assert "1 more port" in item.note
    assert "container.start" not in setup.agents.actions()


def test_cancelled_list_moves_nothing(move, setup):  # noqa: F811
    assert move(cancelled=True).state == "cancelled"
    assert setup.agents.calls == []


def test_same_port_is_preferred(setup, db_session):  # noqa: F811
    target = uuid.UUID(setup.target)
    assert bulk_transfer.pick_port(db_session, setup.server.id, target).port == 25565
    db_session.add(Allocation(node_id=target, ip="198.51.100.7", port=25001))
    db_session.commit()
    db_session.add(Allocation(node_id=target, ip="198.51.100.7", port=24000))
    db_session.commit()
    assert bulk_transfer.pick_port(db_session, setup.server.id, target).port == 25001


def test_endpoint_starts_one_list_at_a_time(client, setup, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        bulk_transfer, "start", lambda b: monkeypatch.setattr(bulk_transfer, "_current", b)
    )
    body = {"server_ids": [str(setup.server.id)], "node_id": setup.target}
    first = client.post("/api/server-moves", json=body, headers=setup.headers)
    assert first.status_code == 202, first.text
    assert client.get("/api/server-moves").json()["items"][0]["state"] == "waiting"
    assert client.post("/api/server-moves", json=body, headers=setup.headers).status_code == 409
    single = client.post(
        setup.url,
        json={"node_id": setup.target, "allocation_id": setup.new_port},
        headers=setup.headers,
    )
    assert single.status_code == 409
    cancelled = client.post("/api/server-moves/cancel", headers=setup.headers).json()
    assert cancelled["cancelled"] is True


def test_endpoint_rejects_unknown_servers(client, setup):  # noqa: F811
    body = {"server_ids": [str(uuid.uuid4())], "node_id": setup.target}
    assert client.post("/api/server-moves", json=body, headers=setup.headers).status_code == 404
