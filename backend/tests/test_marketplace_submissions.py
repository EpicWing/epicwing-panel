"""Marketplace 2.0: submissions in the panel, review, versions and one-click deploy."""

import copy
import uuid

import pytest

from app.models import InstalledPackage, Server, User
from app.schemas.marketplace import is_newer, version_tuple
from app.security.passwords import hash_password
from tests.conftest import TEST_PASSWORD
from tests.factories import make_allocations
from tests.test_marketplace_api import EGG, _fresh_catalog_cache  # noqa: F401
from tests.test_nodes_detail import _create, _login


@pytest.fixture
def member(db_session):
    account = User(
        email="maker@example.test", password_hash=hash_password(TEST_PASSWORD), is_admin=False
    )
    db_session.add(account)
    db_session.commit()
    return account


def _as(client, account):
    return _login(client, account)


def _egg(**changes):
    egg = copy.deepcopy(EGG)
    egg.update(changes)
    return egg


def _submit(client, headers, **changes):
    body = {
        "name": "Echo Bot",
        "category": "bot",
        "description": "Answers with what you say.",
        "icon": "bot",
        "version": "1.0.0",
        "changelog": "First version",
        "egg": _egg(),
        **changes,
    }
    return client.post("/api/marketplace/submissions", json=body, headers=headers)


def _queue(client, headers, state="open"):
    response = client.get("/api/marketplace/reviews", params={"state": state}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _panel_packages(client, headers, **params):
    body = client.get("/api/marketplace", params=params, headers=headers).json()
    return [p for p in body["packages"] if p["source"] == "panel"]


def _approve(client, headers, version_id, **body):
    return client.post(f"/api/marketplace/reviews/{version_id}/approve", json=body, headers=headers)


def test_version_order():
    assert is_newer("1.0.1", "1.0.0")
    assert is_newer("1.10.0", "1.9.9")
    assert is_newer("1.0.0", "1.0.0-beta")
    assert not is_newer("1.0.0", "1.0.0")
    assert not is_newer("0.9.0", "1.0.0")
    assert not is_newer(None, "1.0.0")
    assert version_tuple("2.0.0") > version_tuple("1.99.99")


def test_submitting_needs_login(client):
    assert _submit(client, {}).status_code in (401, 403)


def test_submission_is_hidden_until_approved(client, user, member):
    headers = _as(client, member)
    response = _submit(client, headers)
    assert response.status_code == 201, response.text
    entry = response.json()
    assert entry["status"] == "submitted"
    assert entry["trust"] == "community"
    assert [v["status"] for v in entry["versions"]] == ["submitted"]
    # The person who submitted it sees it, with its state.
    mine = client.get("/api/marketplace/submissions", headers=headers).json()
    assert [m["name"] for m in mine] == ["Echo Bot"]
    # Normal users cannot review or browse the admin marketplace.
    assert client.get("/api/marketplace/reviews", headers=headers).status_code == 403
    assert client.get("/api/marketplace", headers=headers).status_code == 403

    admin = _as(client, user)
    assert _panel_packages(client, admin) == []
    [item] = _queue(client, admin)
    assert item["name"] == "Echo Bot"
    assert item["submitted_by"] == member.email
    assert item["preview"]["docker_image"] == "ghcr.io/ptero-eggs/yolks:python_3.12"
    # No egg exists before the review.
    assert client.get("/api/eggs", headers=admin).json() == []


def test_review_flow_approve(client, user, member, db_session):
    _submit(client, _as(client, member))
    admin = _as(client, user)
    [item] = _queue(client, admin)

    started = client.post(f"/api/marketplace/reviews/{item['id']}/start", headers=admin)
    assert started.status_code == 200
    assert started.json()["status"] == "in_review"
    # Still in the open queue while being checked.
    assert [i["status"] for i in _queue(client, admin)] == ["in_review"]

    approved = _approve(client, admin, item["id"], note="Looks good")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert _queue(client, admin) == []
    assert [i["status"] for i in _queue(client, admin, "done")] == ["approved"]

    [egg] = client.get("/api/eggs", headers=admin).json()
    assert egg["name"] == "Echo Bot"
    assert egg["nest_name"] == "Marketplace"
    [package] = _panel_packages(client, admin)
    assert package["installed"] is True
    assert package["trust"] == "community"
    assert package["icon"] == "bot"
    assert package["entry_id"] == item["entry_id"]

    # A decided version cannot be decided again.
    assert _approve(client, admin, item["id"]).status_code == 409

    headers = _as(client, member)
    [mine] = client.get("/api/marketplace/submissions", headers=headers).json()
    assert mine["status"] == "approved"
    assert mine["versions"][0]["review_note"] == "Looks good"


def test_review_flow_reject_needs_a_reason(client, user, member):
    _submit(client, _as(client, member))
    admin = _as(client, user)
    [item] = _queue(client, admin)
    url = f"/api/marketplace/reviews/{item['id']}/reject"
    assert client.post(url, json={"note": ""}, headers=admin).status_code == 422
    response = client.post(
        url, json={"note": "The install script downloads from http."}, headers=admin
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert _panel_packages(client, admin) == []
    assert client.get("/api/eggs", headers=admin).json() == []

    headers = _as(client, member)
    [mine] = client.get("/api/marketplace/submissions", headers=headers).json()
    assert mine["status"] == "rejected"
    assert mine["review_note"] == "The install script downloads from http."

    # A fixed version puts the template back into the queue.
    again = client.post(
        f"/api/marketplace/submissions/{mine['id']}/versions",
        json={"version": "1.0.1", "egg": _egg()},
        headers=headers,
    )
    assert again.status_code == 201, again.text
    assert again.json()["status"] == "submitted"
    admin = _as(client, user)
    assert [i["version"] for i in _queue(client, admin)] == ["1.0.1"]


def test_admin_can_mark_a_template_verified(client, user, member):
    _submit(client, _as(client, member))
    admin = _as(client, user)
    [item] = _queue(client, admin)
    assert _approve(client, admin, item["id"], trust="verified").status_code == 200
    assert [p["trust"] for p in _panel_packages(client, admin)] == ["verified"]
    assert _panel_packages(client, admin, trust="community") == []
    response = client.patch(
        f"/api/marketplace/entries/{item['entry_id']}",
        json={"trust": "community", "icon": "terminal"},
        headers=admin,
    )
    assert response.status_code == 200
    [package] = _panel_packages(client, admin, trust="community")
    assert package["icon"] == "terminal"


def test_invalid_egg_is_refused(client, member):
    headers = _as(client, member)
    response = _submit(client, headers, egg={"name": "no meta"})
    assert response.status_code == 422
    response = _submit(client, headers, category="plugin")
    assert response.status_code == 422
    # The name becomes the egg name, so it follows the same rules.
    assert _submit(client, headers, name="Bot (Python)").status_code == 422


def test_other_people_cannot_add_versions(client, user, member, db_session):
    entry = _submit(client, _as(client, user)).json()
    headers = _as(client, member)
    url = f"/api/marketplace/submissions/{entry['id']}/versions"
    response = client.post(url, json={"version": "2.0.0", "egg": _egg()}, headers=headers)
    assert response.status_code == 404


def _deploy(client, headers, entry_id, node_id, **changes):
    body = {"name": "Echo 1", "node_id": node_id, "memory_mb": 512, **changes}
    return client.post(f"/api/marketplace/installed/{entry_id}/deploy", json=body, headers=headers)


@pytest.fixture
def approved(client, user, member):
    """An approved community template with version 1.0.0."""
    entry = _submit(client, _as(client, member)).json()
    admin = _as(client, user)
    [item] = _queue(client, admin)
    assert _approve(client, admin, item["id"]).status_code == 200
    return entry


def test_one_click_deploy_uses_template_defaults(client, user, approved, db_session):
    admin = _as(client, user)
    node_id = _create(client, admin)
    make_allocations(client, admin, node_id, 25001, 25002)
    response = _deploy(client, admin, approved["id"], node_id)
    assert response.status_code == 201, response.text
    server = response.json()
    assert server["template_id"] == approved["id"]
    assert server["template_version"] == "1.0.0"
    assert server["template_update_available"] is False
    assert server["memory_mb"] == 512
    assert server["variables"]["MAIN_FILE"] == "bot.py"
    assert server["allocations"][0]["port"] == 25001
    assert server["status"] == "new"
    # The next free port is taken for the next one.
    second = _deploy(client, admin, approved["id"], node_id, name="Echo 2").json()
    assert second["allocations"][0]["port"] == 25002
    assert _deploy(client, admin, approved["id"], node_id, name="Echo 3").status_code == 409


def test_deploy_rejects_bad_values_and_pending_templates(client, user, member):
    pending = _submit(client, _as(client, member)).json()
    admin = _as(client, user)
    node_id = _create(client, admin)
    make_allocations(client, admin, node_id, 25001, 25001)
    assert _deploy(client, admin, pending["id"], node_id).status_code == 409
    [item] = _queue(client, admin)
    _approve(client, admin, item["id"])
    response = _deploy(client, admin, pending["id"], node_id, variables={"NOPE": "1"})
    assert response.status_code == 422


def test_new_version_shows_update_on_the_server(client, user, member, approved, db_session):
    admin = _as(client, user)
    node_id = _create(client, admin)
    make_allocations(client, admin, node_id, 25001, 25001)
    server = _deploy(client, admin, approved["id"], node_id).json()

    headers = _as(client, member)
    url = f"/api/marketplace/submissions/{approved['id']}/versions"
    # Not newer than the approved version.
    old = client.post(url, json={"version": "1.0.0", "egg": _egg()}, headers=headers)
    assert old.status_code in (409, 422)
    older = client.post(url, json={"version": "0.9.0", "egg": _egg()}, headers=headers)
    assert older.status_code == 422
    egg = _egg(docker_images={"Python 3.13": "ghcr.io/ptero-eggs/yolks:python_3.13"})
    egg["variables"] = [
        *egg["variables"],
        {"name": "Prefix", "env_variable": "PREFIX", "default_value": "!"},
    ]
    response = client.post(
        url, json={"version": "1.1.0", "changelog": "Python 3.13", "egg": egg}, headers=headers
    )
    assert response.status_code == 201, response.text
    # Only one version can wait at a time.
    third = client.post(url, json={"version": "1.2.0", "egg": _egg()}, headers=headers)
    assert third.status_code == 409

    admin = _as(client, user)
    # A pending version changes nothing for the server.
    detail = client.get(f"/api/servers/{server['id']}", headers=admin).json()
    assert detail["template_update_available"] is False
    [item] = _queue(client, admin)
    assert item["current_version"] == "1.0.0"
    assert _approve(client, admin, item["id"]).status_code == 200

    detail = client.get(f"/api/servers/{server['id']}", headers=admin).json()
    assert detail["template_update_available"] is True
    assert detail["template_latest_version"] == "1.1.0"
    assert detail["template_version"] == "1.0.0"
    # The server keeps its image until the update is applied.
    assert detail["image"].endswith("python_3.12")

    applied = client.post(f"/api/servers/{server['id']}/template-update", headers=admin)
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["template_version"] == "1.1.0"
    assert body["template_update_available"] is False
    assert body["image"].endswith("python_3.13")
    assert body["variables"]["PREFIX"] == "!"
    assert body["variables"]["MAIN_FILE"] == "bot.py"
    again = client.post(f"/api/servers/{server['id']}/template-update", headers=admin)
    assert again.status_code == 409


def test_owner_cannot_apply_template_update(client, user, member, approved):
    admin = _as(client, user)
    node_id = _create(client, admin)
    make_allocations(client, admin, node_id, 25001, 25001)
    server = _deploy(client, admin, approved["id"], node_id, owner_id=str(member.id)).json()
    headers = _as(client, member)
    response = client.post(f"/api/servers/{server['id']}/template-update", headers=headers)
    assert response.status_code == 403


def test_server_made_by_hand_from_template_egg_is_linked(client, user, approved, db_session):
    admin = _as(client, user)
    node_id = _create(client, admin)
    [allocation] = make_allocations(client, admin, node_id, 25001, 25001)
    egg_id = db_session.get(InstalledPackage, uuid.UUID(approved["id"])).egg_id
    body = {
        "name": "By hand",
        "owner_id": str(user.id),
        "node_id": node_id,
        "egg_id": str(egg_id),
        "allocation_id": allocation,
    }
    response = client.post("/api/servers", json=body, headers=admin)
    assert response.status_code == 201
    assert response.json()["template_version"] == "1.0.0"
    assert db_session.get(Server, uuid.UUID(response.json()["id"])).template_id is not None


def test_withdraw_a_waiting_submission(client, member, db_session):
    headers = _as(client, member)
    entry = _submit(client, headers).json()
    version_id = entry["versions"][0]["id"]
    url = f"/api/marketplace/submissions/{entry['id']}/versions/{version_id}"
    assert client.delete(url, headers=headers).status_code == 204
    assert client.get("/api/marketplace/submissions", headers=headers).json() == []


def test_popular_sort_counts_servers(client, user, member, approved):
    admin = _as(client, user)
    node_id = _create(client, admin)
    make_allocations(client, admin, node_id, 25001, 25003)
    _deploy(client, admin, approved["id"], node_id)
    other = _submit(client, _as(client, member), name="Quiet Bot").json()
    admin = _as(client, user)
    [item] = _queue(client, admin)
    _approve(client, admin, item["id"])
    names = [p["name"] for p in _panel_packages(client, admin, sort="popular")]
    assert names == ["Echo Bot", "Quiet Bot"]
    [quiet] = [p for p in _panel_packages(client, admin) if p["entry_id"] == other["id"]]
    assert quiet["servers"] == 0
    found = _panel_packages(client, admin, q="quiet")
    assert [p["name"] for p in found] == ["Quiet Bot"]
    assert _panel_packages(client, admin, category="database") == []


def test_approve_picks_a_free_egg_name(client, user, member):
    admin = _as(client, user)
    nest = client.post("/api/nests", json={"name": "Marketplace"}, headers=admin).json()
    from tests.factories import make_egg

    make_egg(client, admin, nest["id"], name="Echo Bot")
    _submit(client, _as(client, member))
    admin = _as(client, user)
    [item] = _queue(client, admin)
    assert _approve(client, admin, item["id"]).status_code == 200
    names = sorted(e["name"] for e in client.get("/api/eggs", headers=admin).json())
    assert names == ["Echo Bot", "Echo Bot 2"]


def test_deploy_to_unknown_node(client, user, approved):
    admin = _as(client, user)
    response = _deploy(client, admin, approved["id"], str(uuid.uuid4()))
    assert response.status_code == 404
