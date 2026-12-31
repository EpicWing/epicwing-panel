import asyncio
import importlib
import json
import socket
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.agentlink import commands
from app.agentlink.protocol import CommandResult
from app.models import AuditLog, Egg, Node, NodeWebSettings, Server, ServerDomain, User
from app.models.server import ServerMember, ServerMemberPermission
from app.security.passwords import hash_password
from app.security.server_access import ServerPermission
from app.services import lifecycle, web_domains, web_sync
from tests import test_server_power as base
from tests.conftest import TEST_PASSWORD
from tests.test_nodes_detail import _login

server = base.server
broker = base.broker

IPV4 = "1.2.3.4"
IPV6 = "2a01:4f8::10"


class ProxyAgent:
    """Answers proxy.apply and proxy.status like agent 0.4.0."""

    def __init__(self):
        self.calls = []
        self.apply_error = None
        self.apply_code = None
        self.status_pages = [{"enabled": True, "running": True, "current": True, "domains": []}]
        self.offline = False

    async def send(self, node_id, action, params, timeout=90):
        self.calls.append((action, params))
        if self.offline:
            raise commands.AgentOffline
        if action == "proxy.apply":
            if self.apply_error:
                return CommandResult(
                    type="result", id="x", ok=False, error=self.apply_error, code=self.apply_code
                )
            return CommandResult(type="result", id="x", ok=True, data={"reloaded": True})
        if action == "proxy.status":
            offset = params.get("offset", 0)
            page = next(p for p in self.status_pages if p.get("offset", 0) == offset)
            return CommandResult(type="result", id="x", ok=True, data=page)
        return CommandResult(type="result", id="x", ok=True, data={})

    def applied(self):
        return [params["domains"] for action, params in self.calls if action == "proxy.apply"]


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    monkeypatch.setattr(web_sync, "state", web_sync._State())
    monkeypatch.setattr(web_sync, "notify", lambda db, title, text: notices.append((title, text)))
    notices.clear()


notices: list = []


@pytest.fixture
def agent(monkeypatch):
    fake = ProxyAgent()
    monkeypatch.setattr(commands, "broker", fake)
    connected = SimpleNamespace(is_connected=lambda node_id: True)
    monkeypatch.setattr(web_sync, "registry", connected)
    monkeypatch.setattr(importlib.import_module("app.api.web"), "registry", connected)
    return fake


@pytest.fixture
def dns(monkeypatch):
    records = {}

    def resolve(domain, family):
        a, aaaa = records.get(domain, ([], []))
        return list(a if family == socket.AF_INET else aaaa)

    monkeypatch.setattr(web_domains, "system_resolver", resolve)
    return records


def _node_id(db_session, server):
    return db_session.get(Server, uuid.UUID(server.id)).node_id


def _enable_web(client, db_session, server, version="0.4.0", **body):
    node_id = _node_id(db_session, server)
    node = db_session.get(Node, node_id)
    node.agent_version = version
    db_session.commit()
    payload = {"web_enabled": True, "web_ipv4": IPV4, "acme_ca": "staging", **body}
    response = client.put(f"/api/nodes/{node_id}/web", json=payload, headers=server.headers)
    assert response.status_code == 200, response.text
    return node_id


def _add(client, server, domain="shop.example.com", **body):
    return client.post(
        server.url + "/domains", json={"domain": domain, **body}, headers=server.headers
    )


def _domain(db_session, name):
    db_session.expire_all()
    return db_session.scalar(select(ServerDomain).where(ServerDomain.domain == name))


# Node settings


def test_node_web_settings_are_admin_only(client, db_session, server):
    node_id = _node_id(db_session, server)
    plain = User(email="plain@example.test", password_hash=hash_password(TEST_PASSWORD))
    db_session.add(plain)
    db_session.commit()
    headers = _login(client, plain)
    assert client.get(f"/api/nodes/{node_id}/web", headers=headers).status_code == 403
    body = {"web_enabled": True, "web_ipv4": IPV4}
    assert client.put(f"/api/nodes/{node_id}/web", json=body, headers=headers).status_code == 403


def test_node_web_settings_default_off_and_store(client, db_session, server):
    node_id = _node_id(db_session, server)
    response = client.get(f"/api/nodes/{node_id}/web", headers=server.headers)
    assert response.status_code == 200
    assert response.json()["web_enabled"] is False
    assert response.json()["agent_supports_web"] is False
    _enable_web(client, db_session, server, web_ipv6=IPV6, acme_email="ops@example.org")
    out = client.get(f"/api/nodes/{node_id}/web", headers=server.headers).json()
    assert (out["web_enabled"], out["web_ipv4"], out["web_ipv6"]) == (True, IPV4, IPV6)
    assert out["acme_ca"] == "staging" and out["agent_supports_web"] is True
    entry = db_session.scalar(select(AuditLog).where(AuditLog.action == "node.web.update"))
    assert entry.details["web_ipv4"] == IPV4


def test_node_web_settings_reject_bad_input(client, db_session, server):
    node_id = _node_id(db_session, server)
    url = f"/api/nodes/{node_id}/web"
    for body in (
        {"web_enabled": True},
        {"web_enabled": True, "web_ipv4": "10.1.2.3"},
        {"web_enabled": True, "web_ipv4": IPV4, "acme_ca": "other"},
        {"web_enabled": True, "web_ipv4": IPV4, "unknown": 1},
    ):
        assert client.put(url, json=body, headers=server.headers).status_code == 422, body


# Domains


def test_domains_need_web_hosting_on_the_node(client, server):
    response = _add(client, server)
    assert response.status_code == 409
    listing = client.get(server.url + "/domains", headers=server.headers).json()
    assert listing["web_available"] is False and listing["ipv4"] is None


def test_add_domain_with_dns_ready(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server)
    dns["shop.example.com"] = ([IPV4], [])
    response = _add(client, server, "Shop.Example.com")
    assert response.status_code == 201, response.text
    out = response.json()
    assert out["domain"] == "shop.example.com"
    assert out["status"] == "pending_cert"
    # The server was never installed, so nothing has to be restarted.
    assert out["restart_required"] is False
    # Default port: the primary port of the server.
    assert out["target_port"] == 25001
    assert web_sync.state.nodes[node_id].dirty_since is not None
    listing = client.get(server.url + "/domains", headers=server.headers).json()
    assert listing["ipv4"] == IPV4 and listing["limit"] == 5
    assert [d["domain"] for d in listing["items"]] == ["shop.example.com"]
    entry = db_session.scalar(select(AuditLog).where(AuditLog.action == "server.domain.create"))
    assert entry.details["domain"] == "shop.example.com"


def test_add_domain_waits_for_dns(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server)
    web_sync.state.nodes.clear()
    dns["shop.example.com"] = (["198.51.100.1"], [])
    out = _add(client, server).json()
    assert out["status"] == "pending_dns"
    assert IPV4 in out["reason"] and "198.51.100.1" in out["reason"]
    # Nothing for the proxy yet.
    assert node_id not in web_sync.state.nodes
    # Too soon for a manual check.
    url = f"{server.url}/domains/{out['id']}/check"
    assert client.post(url, headers=server.headers).status_code == 429
    row = _domain(db_session, "shop.example.com")
    row.last_checked_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    dns["shop.example.com"] = ([IPV4], [])
    check = client.post(url, headers=server.headers).json()
    assert check["ok"] is True and check["domain"]["status"] == "pending_cert"
    assert check["a"] == [IPV4]


def test_aaaa_record_without_node_ipv6_is_refused(client, db_session, server, agent, dns):
    _enable_web(client, db_session, server)
    dns["shop.example.com"] = ([IPV4], ["2001:db8::1"])
    out = _add(client, server).json()
    assert out["status"] == "pending_dns"
    assert "AAAA" in out["reason"]


def test_domain_rules(client, db_session, server, agent, dns, monkeypatch):
    _enable_web(client, db_session, server)
    assert _add(client, server, "*.example.com").status_code == 422
    assert _add(client, server, "example.com.").status_code == 422
    assert _add(client, server, redirect_http=False).status_code == 422
    assert _add(client, server, redirect_to=str(uuid.uuid4())).status_code == 422
    assert _add(client, server, target_port=70000).status_code == 422
    assert _add(client, server, target_port=8080).status_code == 201
    # Unique across the panel, also in another spelling.
    assert _add(client, server, "SHOP.example.com").status_code == 409
    # The names of the panel and of nodes are reserved.
    node = db_session.get(Node, _node_id(db_session, server))
    node.fqdn = "node1.example.net"
    db_session.commit()
    assert _add(client, server, "node1.example.net").status_code == 409
    settings = SimpleNamespace(
        epicwing_public_url="https://panel.example.net/", epicwing_web_domains_per_server=5
    )
    monkeypatch.setattr(importlib.import_module("app.api.web"), "get_settings", lambda: settings)
    assert _add(client, server, "panel.example.net").status_code == 409


def test_domain_limit_per_server(client, db_session, server, agent, dns, monkeypatch):
    _enable_web(client, db_session, server)
    settings = SimpleNamespace(epicwing_public_url="", epicwing_web_domains_per_server=2)
    monkeypatch.setattr(importlib.import_module("app.api.web"), "get_settings", lambda: settings)
    assert _add(client, server, "a.example.com").status_code == 201
    assert _add(client, server, "b.example.com").status_code == 201
    response = _add(client, server, "c.example.com")
    assert response.status_code == 409 and "limit" in response.json()["detail"]


def test_delete_domain_marks_the_node(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server)
    dns["shop.example.com"] = ([IPV4], [])
    domain_id = _add(client, server).json()["id"]
    web_sync.state.nodes[node_id].dirty_since = None
    response = client.delete(f"{server.url}/domains/{domain_id}", headers=server.headers)
    assert response.status_code == 204
    assert _domain(db_session, "shop.example.com") is None
    assert web_sync.state.nodes[node_id].dirty_since is not None
    entry = db_session.scalar(select(AuditLog).where(AuditLog.action == "server.domain.delete"))
    assert entry.details["domain"] == "shop.example.com"
    other = client.delete(f"{server.url}/domains/{uuid.uuid4()}", headers=server.headers)
    assert other.status_code == 404


def test_members_need_domains_manage(client, db_session, server, agent, dns):
    _enable_web(client, db_session, server)
    dns["shop.example.com"] = ([IPV4], [])
    _add(client, server)
    row = _domain(db_session, "shop.example.com")
    row.last_error = "acme: 403 urn:ietf:params:acme:error:unauthorized"
    db_session.commit()
    admin_items = client.get(server.url + "/domains", headers=server.headers).json()["items"]
    assert "unauthorized" in admin_items[0]["technical"]
    member = User(email="member@example.test", password_hash=hash_password(TEST_PASSWORD))
    db_session.add(member)
    db_session.flush()
    link = ServerMember(server_id=uuid.UUID(server.id), user_id=member.id)
    db_session.add(link)
    db_session.commit()
    headers = _login(client, member)
    assert client.get(server.url + "/domains", headers=headers).status_code == 403
    db_session.add(
        ServerMemberPermission(member_id=link.id, permission=ServerPermission.DOMAINS_MANAGE)
    )
    db_session.commit()
    items = client.get(server.url + "/domains", headers=headers).json()["items"]
    # The raw proxy error is only for administrators.
    assert items[0]["technical"] is None
    assert items[0]["reason"].startswith("The domain points to this node")


def test_domains_audit_group(client, db_session, server, agent, dns):
    _enable_web(client, db_session, server)
    _add(client, server)
    response = client.get(
        server.url + "/activity", params={"groups": ["domains"]}, headers=server.headers
    )
    assert response.status_code == 200
    assert [i["action"] for i in response.json()["items"]] == ["server.domain.create"]


def test_node_switch_moves_domains(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server)
    dns["shop.example.com"] = ([IPV4], [])
    _add(client, server)
    url = f"/api/nodes/{node_id}/web"
    off = client.put(url, json={"web_enabled": False}, headers=server.headers)
    assert off.status_code == 200
    assert _domain(db_session, "shop.example.com").status == "disabled"
    _enable_web(client, db_session, server)
    assert _domain(db_session, "shop.example.com").status == "pending_dns"
    row = _domain(db_session, "shop.example.com")
    row.status = "active"
    db_session.commit()
    _enable_web(client, db_session, server, web_ipv4="1.2.3.5")
    # A new address needs a new DNS check before the proxy gets the domain again.
    assert _domain(db_session, "shop.example.com").status == "pending_dns"


# Container spec


def test_first_domain_of_an_installed_server_needs_a_restart(
    client, db_session, server, broker, agent, dns
):
    _enable_web(client, db_session, server)
    client.post(server.url + "/install", headers=server.headers)
    assert _add(client, server, "a.example.com").json()["restart_required"] is True
    assert _add(client, server, "b.example.com").json()["restart_required"] is False


def test_web_server_publishes_no_ports(client, db_session, server, broker, agent, dns):
    _enable_web(client, db_session, server)
    _add(client, server)
    assert client.post(server.url + "/install", headers=server.headers).status_code == 200
    params = broker.calls[0][1]
    assert params["web"] is True
    assert params["ports"] == []
    assert params["env"]["SERVER_PORT"] == "25001"


def test_game_server_spec_is_unchanged(client, server, broker):
    client.post(server.url + "/install", headers=server.headers)
    params = broker.calls[0][1]
    assert "web" not in params
    assert params["ports"]


def test_build_spec_and_install_spec():
    srv = SimpleNamespace(id=uuid.uuid4(), startup="", memory_mb=256, cpus=1, image="nginx")
    alloc = SimpleNamespace(ip="1.2.3.4", port=8080)
    spec = lifecycle.build_spec(srv, [alloc], {}, None, web=True)
    assert spec["web"] is True and spec["ports"] == []
    install = lifecycle.build_install_spec(srv, [alloc], {}, None, "echo hi")
    assert "web" not in install and "ports" not in install


def test_web_egg_makes_a_web_server(client, db_session, server, broker):
    srv = db_session.get(Server, uuid.UUID(server.id))
    egg = db_session.get(Egg, srv.egg_id)
    egg.config = json.dumps({"web": {"port": 8080}})
    db_session.commit()
    # The node has no web hosting: the agent would refuse, so the panel does first.
    client.post(server.url + "/install", headers=server.headers)
    assert broker.calls[0][1]["web"] is True


def test_web_egg_needs_a_web_node(client, db_session, server):
    srv = db_session.get(Server, uuid.UUID(server.id))
    egg = db_session.get(Egg, srv.egg_id)
    egg.config = json.dumps({"web": {}})
    db_session.commit()
    body = {
        "name": "Site",
        "owner_id": str(srv.owner_id),
        "node_id": str(srv.node_id),
        "egg_id": str(egg.id),
        "allocation_id": str(uuid.uuid4()),
    }
    response = client.post("/api/servers", json=body, headers=server.headers)
    assert response.status_code == 409
    assert "web" in response.json()["detail"]


def test_server_delete_marks_the_node(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server)
    dns["shop.example.com"] = ([IPV4], [])
    _add(client, server)
    web_sync.state.nodes[node_id].dirty_since = None
    assert client.delete(server.url, headers=server.headers).status_code == 204
    assert _domain(db_session, "shop.example.com") is None
    assert web_sync.state.nodes[node_id].dirty_since is not None


# Sync to the agent


def _set_status(db_session, name, status):
    row = _domain(db_session, name)
    row.status = status
    db_session.commit()


def test_apply_sends_the_complete_set(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server)
    for name in ("b.example.com", "a.example.com", "c.example.com", "d.example.com"):
        _add(client, server, name)
    _set_status(db_session, "a.example.com", "pending_cert")
    _set_status(db_session, "b.example.com", "active")
    _set_status(db_session, "c.example.com", "error")
    # d stays in pending_dns and must not reach the proxy.
    assert asyncio.run(web_sync.apply_node(db_session, node_id)) is True
    container = lifecycle.container_name(uuid.UUID(server.id))
    assert agent.applied() == [
        [
            {"domain": "a.example.com", "server": container, "port": 25001},
            {"domain": "b.example.com", "server": container, "port": 25001},
            {"domain": "c.example.com", "server": container, "port": 25001},
        ]
    ]
    settings = db_session.get(NodeWebSettings, node_id)
    assert settings.proxy_status == "applied" and settings.proxy_last_sync_at is not None


def test_apply_with_web_off_clears_the_proxy(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server)
    dns["shop.example.com"] = ([IPV4], [])
    _add(client, server)
    client.put(f"/api/nodes/{node_id}/web", json={"web_enabled": False}, headers=server.headers)
    asyncio.run(web_sync.apply_node(db_session, node_id))
    assert agent.applied() == [[]]


def test_apply_waits_for_new_agents(client, db_session, server, agent):
    node_id = _enable_web(client, db_session, server, version="0.3.6-beta")
    assert asyncio.run(web_sync.apply_node(db_session, node_id)) is False
    assert agent.calls == []
    assert db_session.get(NodeWebSettings, node_id).proxy_status == "agent_too_old"


def test_apply_failure_is_stored_for_admins(client, db_session, server, agent):
    node_id = _enable_web(client, db_session, server)
    agent.apply_error = "Bind for 1.2.3.4:443 failed: port is already allocated"
    agent.apply_code = "PORT_IN_USE"
    assert asyncio.run(web_sync.apply_node(db_session, node_id)) is False
    out = client.get(f"/api/nodes/{node_id}/web", headers=server.headers).json()
    assert out["proxy_status"] == "port_in_use"
    assert "already allocated" in out["proxy_last_error"]
    assert "80 or 443" in out["proxy_message"]


def test_changes_are_bundled(client, db_session, server, agent):
    node_id = _enable_web(client, db_session, server)
    web_sync.state.nodes.clear()
    web_sync.mark_dirty(node_id, now=1000.0)
    web_sync.mark_dirty(node_id, now=1002.0)
    # The first mark counts, later ones do not push the send out.
    assert web_sync.state.nodes[node_id].dirty_since == 1000.0
    assert not web_sync.due_for_apply(node_id, 1003.0)
    assert web_sync.due_for_apply(node_id, 1000.0 + web_sync.DEBOUNCE_SECONDS)
    asyncio.run(web_sync.apply_node(db_session, node_id, now=1010.0))
    web_sync.mark_dirty(node_id, now=1011.0)
    # Not more often than every MIN_APPLY_SECONDS.
    assert not web_sync.due_for_apply(node_id, 1020.0)
    assert web_sync.due_for_apply(node_id, 1010.0 + web_sync.MIN_APPLY_SECONDS)
    # A reconnect of the agent sends at once.
    web_sync.on_agent_connected(node_id)
    assert web_sync.due_for_apply(node_id, 1012.0)


def test_tick_applies_after_reconnect_and_reads_status(client, db_session, server, agent):
    node_id = _enable_web(client, db_session, server)
    web_sync.on_agent_connected(node_id)
    asyncio.run(web_sync.tick(db_session, now=5000.0))
    assert [a for a, _ in agent.calls] == ["proxy.apply"]
    # The status follows a little later, when the proxy had time to start.
    asyncio.run(web_sync.tick(db_session, now=5001.0))
    assert len(agent.calls) == 1
    asyncio.run(web_sync.tick(db_session, now=5000.0 + web_sync.STATUS_AFTER_APPLY_SECONDS))
    assert [a for a, _ in agent.calls] == ["proxy.apply", "proxy.status"]


def test_status_is_stored_per_domain(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server, acme_ca="staging")
    for name in ("a.example.com", "b.example.com", "c.example.com"):
        _add(client, server, name)
        _set_status(db_session, name, "pending_cert")
    _set_status(db_session, "c.example.com", "active")
    soon = (datetime.now(UTC) + timedelta(days=60)).replace(microsecond=0)
    agent.status_pages = [
        {
            "enabled": True,
            "running": True,
            "current": True,
            "acme_ca": "staging",
            "image": "caddy:2.11.9-alpine@sha256:abc",
            "total": 3,
            "offset": 0,
            "next": 2,
            "domains": [
                {"domain": "a.example.com", "state": "active", "not_after": soon.isoformat()},
                {"domain": "b.example.com", "state": "pending", "error": "acme: 403 forbidden"},
            ],
        },
        {
            "enabled": True,
            "offset": 2,
            "next": -1,
            "domains": [
                {"domain": "c.example.com", "state": "expired", "not_after": "2026-01-01T00:00:00Z"}
            ],
        },
    ]
    assert asyncio.run(web_sync.poll_status(db_session, node_id)) is True
    a, b, c = (_domain(db_session, n) for n in ("a.example.com", "b.example.com", "c.example.com"))
    assert a.status == "active" and a.last_error is None
    assert a.cert_not_after.replace(tzinfo=UTC) == soon
    assert b.status == "pending_cert" and "403" in b.last_error
    assert c.status == "error"
    settings = db_session.get(NodeWebSettings, node_id)
    assert settings.proxy_status == "running"
    assert settings.proxy_version == "caddy:2.11.9-alpine@sha256:abc"
    assert [p for a, p in agent.calls if a == "proxy.status"] == [{}, {"offset": 2}]


def test_status_reports_problems_of_the_node(client, db_session, server, agent):
    node_id = _enable_web(client, db_session, server, acme_ca="production")
    agent.status_pages = [
        {"enabled": True, "running": True, "current": False, "acme_ca": "staging"}
    ]
    asyncio.run(web_sync.poll_status(db_session, node_id))
    settings = db_session.get(NodeWebSettings, node_id)
    assert settings.proxy_status == "out_of_sync"
    assert "staging" in settings.proxy_last_error
    assert web_sync.state.nodes[node_id].dirty_since is not None
    agent.status_pages = [{"enabled": False}]
    asyncio.run(web_sync.poll_status(db_session, node_id))
    assert db_session.get(NodeWebSettings, node_id).proxy_status == "disabled_on_node"


def test_expiring_certificates_warn_once(client, db_session, server, agent, dns):
    _enable_web(client, db_session, server)
    _add(client, server)
    row = _domain(db_session, "shop.example.com")
    row.status = "active"
    row.cert_not_after = datetime.now(UTC) + timedelta(days=5)
    db_session.commit()
    assert web_sync.warn_expiring(db_session) == ["shop.example.com"]
    assert web_sync.warn_expiring(db_session) == []
    assert len(notices) == 1 and "shop.example.com" in notices[0][1]
    row.cert_not_after = datetime.now(UTC) + timedelta(days=40)
    db_session.commit()
    assert web_sync.warn_expiring(db_session) == []


def test_dns_loop_moves_domains_on(client, db_session, server, agent, dns):
    node_id = _enable_web(client, db_session, server)
    _add(client, server)
    assert _domain(db_session, "shop.example.com").status == "pending_dns"
    # Checked a moment ago: not due yet.
    assert asyncio.run(web_sync.check_pending_dns(db_session)) == 0
    row = _domain(db_session, "shop.example.com")
    row.last_checked_at = datetime.now(UTC) - timedelta(seconds=web_sync.DNS_FAST_SECONDS + 1)
    db_session.commit()
    dns["shop.example.com"] = ([IPV4], [])
    assert asyncio.run(web_sync.check_pending_dns(db_session)) == 1
    row = _domain(db_session, "shop.example.com")
    assert row.status == "pending_cert" and row.verified_at is not None
    assert web_sync.state.nodes[node_id].dirty_since is not None


def test_manual_sync(client, db_session, server, agent):
    node_id = _enable_web(client, db_session, server)
    response = client.post(f"/api/nodes/{node_id}/web/sync", headers=server.headers)
    assert response.status_code == 200, response.text
    assert [a for a, _ in agent.calls] == ["proxy.apply", "proxy.status"]
    assert response.json()["proxy_status"] == "running"


def test_reconnect_marks_the_node(monkeypatch):
    node_id = uuid.uuid4()
    web_sync.on_agent_connected(node_id)
    assert web_sync.due_for_apply(node_id, 0.0)


def test_transfer_with_domains_is_refused(client, db_session, server, agent, dns):
    _enable_web(client, db_session, server)
    _add(client, server)
    srv = db_session.get(Server, uuid.UUID(server.id))
    srv.status = "offline"
    db_session.commit()
    target = client.post("/api/nodes", json={"name": "node-2"}, headers=server.headers).json()
    port = client.post(
        f"/api/nodes/{target['node']['id']}/allocations",
        json={"ip": "198.51.100.7", "port_start": 25565, "port_end": None},
        headers=server.headers,
    ).json()[0]["id"]
    response = client.post(
        server.url + "/node-transfer",
        json={"node_id": target["node"]["id"], "allocation_id": port},
        headers=server.headers,
    )
    assert response.status_code == 409
    assert "domains" in response.json()["detail"]
