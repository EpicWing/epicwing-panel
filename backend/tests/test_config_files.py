# 0.0.0.0 is test data for config files here, not a listening socket.
# ruff: noqa: S104
import asyncio
import base64
import importlib
import json
import uuid

import pytest
import yaml

from app.agentlink.protocol import CommandResult
from app.models import Egg, Server
from app.services import config_files as cf
from tests.test_servers import _post, env  # noqa: F401

CTX = cf.Context(ip="203.0.113.5", port=25001, memory_mb=2048, variables={"MAX_PLAYERS": "20"})


def test_parse_spec_reads_the_pterodactyl_string_form():
    files = json.dumps(
        {
            "server.properties": {
                "parser": "properties",
                "find": {"server-port": "{{server.build.default.port}}", "white-list": True},
            },
            "broken": "x",
            "nothing.yml": {"parser": "yml", "find": {}},
        }
    )
    [entry] = cf.parse_spec(json.dumps({"files": files}))
    assert entry.path == "server.properties"
    assert entry.parser == "properties"
    assert entry.find == {"server-port": "{{server.build.default.port}}", "white-list": "true"}
    assert cf.parse_spec("not json") == []
    assert cf.parse_spec(json.dumps({"files": "{"})) == []


def test_render_fills_in_known_placeholders_and_skips_unknown_ones():
    assert cf.render("{{server.build.default.port}}", CTX) == "25001"
    assert cf.render("{{ server.build.env.MAX_PLAYERS }} players", CTX) == "20 players"
    assert cf.render("{{env.MISSING}}", CTX) == ""
    assert cf.render("{{server.build.default.ip}}", CTX) == "203.0.113.5"
    assert cf.render("{{config.docker.interface}}", CTX) is None


def test_properties_keeps_comments_and_adds_missing_keys():
    text = "#Minecraft server properties\nmotd=Hello\nserver-port=25565\n"
    out = cf.apply_properties(text, {"server-port": "25001", "query.port": "25001"})
    assert out == "#Minecraft server properties\nmotd=Hello\nserver-port=25001\nquery.port=25001\n"


def test_ini_sections_with_dots_and_new_keys():
    text = "[/Script/Engine.GameSession]\nMaxPlayers=4\n\n[NETWORK]\nname=x\n"
    out = cf.apply_ini(
        text,
        {
            "[/Script/Engine.GameSession].MaxPlayers": "20",
            "NETWORK.server_port": "11000",
            "SHARD.is_master": "true",
        },
    )
    assert out == (
        "[/Script/Engine.GameSession]\nMaxPlayers=20\n\n"
        "[NETWORK]\nname=x\nserver_port=11000\n"
        "[SHARD]\nis_master=true\n"
    )


def test_file_replaces_lines_that_start_with_the_key():
    text = 'bind = "0.0.0.0:25577"\nmotd = "x"\n'
    out = cf.apply_file(text, {"bind = ": 'bind = "0.0.0.0:25001"', "missing": "never"})
    assert out == 'bind = "0.0.0.0:25001"\nmotd = "x"\n'


def test_json_paths_indexes_and_types():
    text = json.dumps({"game": {"name": "old", "slots": 4}, "userGroups": [{"name": "Admin"}]})
    out = json.loads(
        cf.apply_json(
            text,
            {
                "game.name": "Epic",
                "game.slots": "20",
                "userGroups[0].password": "pw",
                "userGroups[1].name": "Friend",
                "public": "true",
            },
        )
    )
    assert out["game"] == {"name": "Epic", "slots": 20}
    assert out["userGroups"] == [{"name": "Admin", "password": "pw"}, {"name": "Friend"}]
    assert out["public"] is True


def test_yaml_nested_keys():
    text = "server:\n  port: 2333\n  address: 127.0.0.1\nlavalink:\n  password: x\n"
    out = yaml.safe_load(cf.apply_yaml(text, {"server.port": "25001", "server.address": "0.0.0.0"}))
    assert out == {"server": {"port": 25001, "address": "0.0.0.0"}, "lavalink": {"password": "x"}}


class Files:
    """Fake file commands of an agent."""

    def __init__(self, files: dict[str, str]):
        self.files = dict(files)
        self.writes: list[str] = []

    async def send(self, action, params):
        path = params["path"]
        if action == "file.read":
            if path not in self.files:
                return False, {}, "open x: no such file or directory"
            data = base64.b64encode(self.files[path].encode()).decode()
            return True, {"data": data, "eof": True}, ""
        self.files[path] = base64.b64decode(params["data"]).decode()
        self.writes.append(path)
        return True, {}, ""


def test_apply_all_creates_skips_and_reports():
    files = Files({"server.properties": "server-port=25565\n", "bad.json": "{oops"})
    spec = [
        cf.ConfigFile(
            "server.properties", "properties", {"server-port": "{{server.build.default.port}}"}
        ),
        cf.ConfigFile("new.ini", "ini", {"a.b": "1"}),
        cf.ConfigFile("absent.cfg", "file", {"x": "y"}),
        cf.ConfigFile("bad.json", "json", {"a": "1"}),
        cf.ConfigFile("world.xml", "xml", {"a": "1"}),
    ]
    notes = asyncio.run(cf.apply_all(files.send, spec, CTX))
    assert files.files["server.properties"] == "server-port=25001\n"
    assert files.files["new.ini"] == "[a]\nb=1\n"
    assert "absent.cfg" not in files.files
    assert files.files["bad.json"] == "{oops"
    assert any(n.startswith("bad.json: not changed") for n in notes)
    assert any("xml is not supported" in n for n in notes)
    # A second run changes nothing.
    files.writes.clear()
    asyncio.run(cf.apply_all(files.send, spec[:2], CTX))
    assert files.writes == []


class Agent:
    def __init__(self):
        self.actions = []
        self.written = {}

    async def send(self, node_id, action, params, timeout=90):
        self.actions.append(action)
        if action == "file.read":
            data = base64.b64encode(b"motd=Hi\nserver-port=25565\n").decode()
            return CommandResult(
                type="result", id="x", ok=True, error=None, data={"data": data, "eof": True}
            )
        if action == "file.write":
            self.written[params["path"]] = base64.b64decode(params["data"]).decode()
        return CommandResult(type="result", id="x", ok=True, error=None, data={})


@pytest.fixture
def agent(monkeypatch):
    agent = Agent()
    monkeypatch.setattr(importlib.import_module("app.api.servers"), "broker", agent)
    return agent


def test_start_writes_the_port_before_the_container_is_created(client, env, db_session, agent):  # noqa: F811
    server = db_session.get(Server, uuid.UUID(_post(client, env).json()["id"]))
    server.status = "offline"
    egg = db_session.get(Egg, server.egg_id)
    egg.config = json.dumps(
        {
            "files": json.dumps(
                {
                    "server.properties": {
                        "parser": "properties",
                        "find": {
                            "server-ip": "0.0.0.0",
                            "server-port": "{{server.build.default.port}}",
                        },
                    }
                }
            )
        }
    )
    db_session.commit()
    response = client.post(
        f"/api/servers/{server.id}/power", json={"action": "start"}, headers=env.headers
    )
    assert response.status_code == 200, response.text
    actions = agent.actions
    write = actions.index("file.write")
    assert actions.index("file.read") < write < actions.index("container.create")
    assert actions[-1] == "container.start"
    port = response.json()["allocations"][0]["port"]
    assert agent.written["server.properties"] == f"motd=Hi\nserver-port={port}\nserver-ip=0.0.0.0\n"
