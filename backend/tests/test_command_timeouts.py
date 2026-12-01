import asyncio
import uuid

from app.agentlink import protocol
from app.agentlink.commands import CommandBroker
from tests import test_server_power as base

server = base.server
broker = base.broker


def test_create_and_install_get_the_long_timeout():
    # container.create may have to pull a large image first.
    assert protocol.command_timeout("container.create") == protocol.INSTALL_COMMAND_TIMEOUT_SECONDS
    assert protocol.command_timeout("container.install") == protocol.INSTALL_COMMAND_TIMEOUT_SECONDS
    assert protocol.command_timeout("container.start") == protocol.COMMAND_TIMEOUT_SECONDS
    assert protocol.command_timeout("proxy.apply") == protocol.COMMAND_TIMEOUT_SECONDS


class _Socket:
    def __init__(self):
        self.sent = []

    async def send_json(self, data):
        self.sent.append(data)


class _Agents:
    def __init__(self, socket):
        self.socket = socket

    def connection(self, node_id):
        return self.socket


def test_broker_picks_the_timeout_per_action(monkeypatch):
    seen = []

    async def fake_wait_for(future, timeout):
        seen.append(timeout)
        future.cancel()
        raise TimeoutError

    monkeypatch.setattr("app.agentlink.commands.asyncio.wait_for", fake_wait_for)
    commands = CommandBroker(_Agents(_Socket()))

    async def run(action, **kwargs):
        try:
            await commands.send(uuid.uuid4(), action, {}, **kwargs)
        except TimeoutError:
            pass

    asyncio.run(run("container.create"))
    asyncio.run(run("container.status"))
    asyncio.run(run("container.create", timeout=5))
    assert seen == [protocol.INSTALL_COMMAND_TIMEOUT_SECONDS, protocol.COMMAND_TIMEOUT_SECONDS, 5]


def test_install_and_start_send_create_with_the_long_timeout(client, server, broker):
    client.post(server.url + "/install", headers=server.headers)
    client.post(server.url + "/power", json={"action": "start"}, headers=server.headers)
    creates = [
        t
        for (action, _), t in zip(broker.calls, broker.timeouts_seen, strict=True)
        if action == "container.create"
    ]
    assert len(creates) == 2
    assert all(t == protocol.INSTALL_COMMAND_TIMEOUT_SECONDS for t in creates)
