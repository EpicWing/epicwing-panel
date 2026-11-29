import io
import json
import uuid

import pytest
from PIL import Image

from app.models import Egg, Server, ServerCardImage
from app.services import card_backgrounds as cb
from app.services import images
from tests.test_server_access import P, _grant, _login, world  # noqa: F401 - fixture

RAW = {"Content-Type": "application/octet-stream"}
SID = uuid.UUID("00000000-0000-4000-8000-0000000000aa")


def _image(fmt="PNG", size=(1600, 900), color=(200, 40, 40), **save) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt, **save)
    return out.getvalue()


# --- resolution -------------------------------------------------------------------


def test_registry_has_default_and_bundled_presets():
    reg = cb.registry()
    assert reg.default in reg.presets
    for key in ("epicwing", "circuit"):
        assert key in reg.presets
        assert reg.presets[key].path.is_file()


def test_resolve_upload_uses_own_image():
    result = cb.resolve(SID, "upload", None, "ab" * 32, "circuit")
    assert result.source == "upload"
    assert result.url == f"/api/servers/{SID}/card-background?v={'ab' * 8}"


def test_resolve_upload_without_image_falls_back_to_default():
    result = cb.resolve(SID, "upload", None, None, "circuit")
    assert result.source == "default"
    assert result.url == cb.preset_url(cb.registry().default)


def test_resolve_preset():
    result = cb.resolve(SID, "preset", "circuit", None, "circuit")
    assert (result.source, result.url) == ("preset", cb.preset_url("circuit"))


def test_resolve_unknown_preset_falls_back_to_default():
    assert cb.resolve(SID, "preset", "gone", None, "circuit").source == "default"


def test_resolve_default_ignores_egg():
    assert cb.resolve(SID, "default", "circuit", "ab" * 32, "circuit").source == "default"


@pytest.mark.parametrize("mode", ["auto", None])
def test_resolve_auto_uses_egg_motif(mode):
    result = cb.resolve(SID, mode, None, None, "circuit")
    assert (result.source, result.url) == ("egg", cb.preset_url("circuit"))


@pytest.mark.parametrize("egg_background", [None, "", "removed-motif"])
def test_resolve_auto_without_egg_motif_is_neutral(egg_background):
    assert cb.resolve(SID, "auto", None, None, egg_background).source == "default"


def test_preset_url_changes_with_file_content():
    assert cb.preset_url("circuit").startswith("/api/card-backgrounds/circuit?v=")


def test_manifest_entries_are_data_only(tmp_path):
    # A new motif is one file plus one entry, broken entries are skipped.
    Image.new("RGB", (960, 480)).save(tmp_path / "neutral.webp", "WEBP")
    Image.new("RGB", (960, 480)).save(tmp_path / "space.webp", "WEBP")
    manifest = {
        "default": "neutral",
        "presets": [
            {"key": "neutral", "label": "Neutral", "file": "neutral.webp"},
            {"key": "space", "label": "Space", "file": "space.webp", "eggs": ["Space Game"]},
            {"key": "missing", "label": "Missing", "file": "nope.webp"},
            {"key": "Bad Key", "label": "Bad", "file": "space.webp"},
            {"key": "escape", "label": "Escape", "file": "../space.webp"},
        ],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    reg = cb._load(tmp_path)
    assert set(reg.presets) == {"neutral", "space"}
    assert reg.presets["space"].eggs == ("Space Game",)


def test_default_for_egg_is_an_exact_match():
    assert cb.default_for_egg("Static Website") == "circuit"
    assert cb.default_for_egg("static website") == "circuit"
    # Games get no bundled motif, they show the neutral default.
    assert cb.default_for_egg("Paper") is None
    # No guessing from parts of the name.
    assert cb.default_for_egg("My Static Website") is None


def test_apply_egg_defaults_only_fills_undecided(db_session):
    from app.models import Nest

    nest = Nest(name="Games")
    db_session.add(nest)
    db_session.flush()
    rows = {
        "Static Website": None,
        "Discord Bot Python": "",  # admin chose no motif
        "Discord Bot Node.js": "epicwing",  # admin chose another motif
        "Unknown Game": None,
    }
    for name, value in rows.items():
        db_session.add(Egg(nest_id=nest.id, name=name, docker_image="x", card_background=value))
    db_session.commit()
    assert cb.apply_egg_defaults(db_session) == 1
    found = {e.name: e.card_background for e in db_session.query(Egg)}
    assert found == {
        "Static Website": "circuit",
        "Discord Bot Python": "",
        "Discord Bot Node.js": "epicwing",
        "Unknown Game": None,
    }


# --- image processing -------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_fit_webp_scales_and_crops_to_card_size(fmt):
    data = images.fit_webp(_image(fmt, (3000, 1000)), cb.WIDTH, cb.HEIGHT)
    with Image.open(io.BytesIO(data)) as result:
        assert result.format == "WEBP"
        assert result.size == (cb.WIDTH, cb.HEIGHT)


def test_fit_webp_drops_metadata():
    source = Image.new("RGB", (1200, 600), (10, 20, 30))
    exif = source.getexif()
    exif[0x010E] = "secret description"
    out = io.BytesIO()
    source.save(out, "JPEG", exif=exif)
    data = images.fit_webp(out.getvalue(), cb.WIDTH, cb.HEIGHT)
    assert b"secret description" not in data


def test_fit_webp_flattens_transparency():
    out = io.BytesIO()
    Image.new("RGBA", (1000, 500), (0, 0, 0, 0)).save(out, "PNG")
    data = images.fit_webp(out.getvalue(), cb.WIDTH, cb.HEIGHT)
    with Image.open(io.BytesIO(data)) as result:
        assert result.mode == "RGB"


def test_fit_webp_rejects_broken_file_with_valid_header():
    with pytest.raises(images.ImageError):
        images.fit_webp(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, cb.WIDTH, cb.HEIGHT)


def test_fit_webp_rejects_too_many_pixels(monkeypatch):
    monkeypatch.setattr(images, "MAX_PIXELS", 1000)
    with pytest.raises(images.ImageError):
        images.fit_webp(_image(size=(100, 100)), cb.WIDTH, cb.HEIGHT)


def test_fit_webp_rejects_tiny_images():
    with pytest.raises(images.ImageError):
        images.fit_webp(_image(size=(20, 20)), cb.WIDTH, cb.HEIGHT)


# --- API --------------------------------------------------------------------------


def _admin(client, world):  # noqa: F811
    return _login(client, world.admin)


def test_existing_servers_resolve_to_neutral_default(client, world):  # noqa: F811
    server = client.get(world.url, headers=_admin(client, world)).json()
    assert server["card_background_mode"] == "auto"
    assert server["card_background_source"] == "default"
    assert server["card_background_url"] == cb.preset_url(cb.registry().default)
    assert server["card_background_has_image"] is False


def test_auto_follows_the_egg(client, world, db_session):  # noqa: F811
    server = db_session.get(Server, uuid.UUID(world.server_id))
    db_session.get(Egg, server.egg_id).card_background = "circuit"
    db_session.commit()
    body = client.get(world.url, headers=_admin(client, world)).json()
    assert (body["card_background_source"], body["card_background_url"]) == (
        "egg",
        cb.preset_url("circuit"),
    )


def test_preset_mode_is_saved(client, world):  # noqa: F811
    headers = _admin(client, world)
    response = client.patch(
        world.url,
        json={"card_background_mode": "preset", "card_background_key": "circuit"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["card_background_url"] == cb.preset_url("circuit")
    again = client.get(world.url, headers=headers).json()
    assert again["card_background_mode"] == "preset"
    assert again["card_background_key"] == "circuit"


@pytest.mark.parametrize(
    "body",
    [
        {"card_background_mode": "preset"},
        {"card_background_mode": "preset", "card_background_key": "nope"},
        {"card_background_mode": "upload"},
        {"card_background_mode": "fancy"},
    ],
)
def test_invalid_choices_are_rejected(client, world, body):  # noqa: F811
    response = client.patch(world.url, json=body, headers=_admin(client, world))
    assert response.status_code == 422


def test_upload_stores_optimized_image(client, world, db_session):  # noqa: F811
    headers = _admin(client, world)
    original = _image("JPEG", (4000, 3000), quality=95)
    response = client.put(
        world.url + "/card-background", content=original, headers={**headers, **RAW}
    )
    assert response.status_code == 204, response.text
    row = db_session.get(ServerCardImage, uuid.UUID(world.server_id))
    assert row.content_type == "image/webp"
    assert len(row.data) < len(original)
    with Image.open(io.BytesIO(row.data)) as stored:
        assert stored.size == (cb.WIDTH, cb.HEIGHT)

    server = client.get(world.url, headers=headers).json()
    assert server["card_background_mode"] == "upload"
    assert server["card_background_source"] == "upload"
    assert server["card_background_has_image"] is True

    image = client.get(server["card_background_url"], headers=headers)
    assert image.status_code == 200
    assert image.content == row.data
    assert image.headers["content-type"] == "image/webp"
    assert "immutable" in image.headers["cache-control"]
    assert image.headers["x-content-type-options"] == "nosniff"
    etag = image.headers["etag"]
    cached = client.get(server["card_background_url"], headers={**headers, "If-None-Match": etag})
    assert cached.status_code == 304


@pytest.mark.parametrize(
    "data",
    [b"", b"just text", b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'],
)
def test_upload_rejects_non_images(client, world, data):  # noqa: F811
    response = client.put(
        world.url + "/card-background", content=data, headers={**_admin(client, world), **RAW}
    )
    assert response.status_code == 415


def test_upload_rejects_broken_image(client, world):  # noqa: F811
    data = b"\xff\xd8\xff\xe0" + b"\x00" * 64
    response = client.put(
        world.url + "/card-background", content=data, headers={**_admin(client, world), **RAW}
    )
    assert response.status_code == 422


def test_upload_rejects_too_large(client, world):  # noqa: F811
    data = b"\x89PNG\r\n\x1a\n" + b"\x00" * cb.MAX_UPLOAD_BYTES
    response = client.put(
        world.url + "/card-background", content=data, headers={**_admin(client, world), **RAW}
    )
    assert response.status_code == 413


def test_delete_returns_to_auto(client, world, db_session):  # noqa: F811
    headers = _admin(client, world)
    url = world.url + "/card-background"
    assert client.put(url, content=_image(), headers={**headers, **RAW}).status_code == 204
    assert client.delete(url, headers=headers).status_code == 204
    server = client.get(world.url, headers=headers).json()
    assert server["card_background_mode"] == "auto"
    assert server["card_background_has_image"] is False
    assert db_session.get(ServerCardImage, uuid.UUID(world.server_id)) is None
    assert client.get(url, headers=headers).status_code == 404


def test_member_needs_settings_update(client, world, db_session):  # noqa: F811
    _grant(db_session, world, world.member, P.VIEW)
    headers = _login(client, world.member)
    url = world.url + "/card-background"
    assert client.put(url, content=_image(), headers={**headers, **RAW}).status_code == 403
    response = client.patch(world.url, json={"card_background_mode": "default"}, headers=headers)
    assert response.status_code == 403


def test_member_with_settings_update_may_choose(client, world, db_session):  # noqa: F811
    _grant(db_session, world, world.member, P.VIEW, P.SETTINGS_UPDATE)
    headers = _login(client, world.member)
    response = client.patch(world.url, json={"card_background_mode": "default"}, headers=headers)
    assert response.status_code == 200, response.text
    url = world.url + "/card-background"
    assert client.put(url, content=_image(), headers={**headers, **RAW}).status_code == 204


def test_presets_are_listed_and_served(client, world):  # noqa: F811
    headers = _admin(client, world)
    presets = client.get("/api/card-backgrounds", headers=headers).json()
    keys = [p["key"] for p in presets]
    assert "circuit" in keys
    assert sum(p["is_default"] for p in presets) == 1
    circuit = next(p for p in presets if p["key"] == "circuit")
    image = client.get(circuit["url"], headers=headers)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/webp"
    assert "max-age=31536000" in image.headers["cache-control"]
    assert client.get("/api/card-backgrounds/nope", headers=headers).status_code == 404


def test_egg_background_is_validated_and_saved(client, world, db_session):  # noqa: F811
    headers = _admin(client, world)
    egg_id = str(db_session.get(Server, uuid.UUID(world.server_id)).egg_id)
    bad = client.patch(f"/api/eggs/{egg_id}", json={"card_background": "nope"}, headers=headers)
    assert bad.status_code == 422
    good = client.patch(f"/api/eggs/{egg_id}", json={"card_background": "circuit"}, headers=headers)
    assert good.status_code == 200
    assert good.json()["card_background"] == "circuit"
    none = client.patch(f"/api/eggs/{egg_id}", json={"card_background": ""}, headers=headers)
    assert none.json()["card_background"] == ""


def test_removed_motif_reads_as_not_chosen(client, world, db_session):  # noqa: F811
    # An egg or server that still points to a removed motif shows the neutral default,
    # and sending the form back unchanged is not rejected.
    server = db_session.get(Server, uuid.UUID(world.server_id))
    db_session.get(Egg, server.egg_id).card_background = "removed-motif"
    server.card_background_mode = "preset"
    server.card_background_key = "removed-motif"
    db_session.commit()
    headers = _admin(client, world)
    egg_id = str(server.egg_id)
    egg = client.get(f"/api/eggs/{egg_id}", headers=headers).json()
    assert egg["card_background"] is None
    saved = client.patch(f"/api/eggs/{egg_id}", json={"description": "x"}, headers=headers)
    assert saved.status_code == 200, saved.text
    body = client.get(world.url, headers=headers).json()
    assert body["card_background_key"] is None
    assert body["card_background_source"] == "default"
