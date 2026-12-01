import json
from types import SimpleNamespace

from app.services import eggio
from app.services.web import egg_web_config, egg_web_port


def _egg(config):
    return {
        "meta": {"version": "PTDL_v2"},
        "name": "Site",
        "docker_images": {"img:1": "img:1"},
        "startup": "run",
        "config": config,
    }


def test_web_section_survives_import_and_export():
    for raw in ({"port_env": "SERVER_PORT", "proto": "http"}, '{"port_env": "SERVER_PORT"}'):
        fields, config, warnings = eggio.import_egg(_egg({"web": raw}))
        stored = json.loads(config)
        assert stored["web"] == {"port_env": "SERVER_PORT", "proto": "http"}
        assert warnings == []
        egg = SimpleNamespace(
            config=config,
            stop_command="",
            name="Site",
            description="",
            docker_image="img:1",
            startup="run",
            install_script="",
        )
        exported = eggio.export_egg(egg, [])
        again = json.loads(eggio.import_egg(exported)[1])
        assert again["web"] == stored["web"]


def test_web_section_is_cleaned():
    _, config, warnings = eggio.import_egg(
        _egg({"web": {"port": 8080, "port_env": "bad name", "proto": "https", "x": 1}})
    )
    assert json.loads(config)["web"] == {"port": 8080, "proto": "http"}
    assert warnings
    _, config, warnings = eggio.import_egg(_egg({"web": "not json"}))
    assert "web" not in json.loads(config) and warnings


def test_eggs_without_web_are_unchanged():
    _, config, _ = eggio.import_egg(_egg({"files": "{}"}))
    assert "web" not in json.loads(config)
    egg = SimpleNamespace(config=config)
    assert egg_web_config(egg) is None


def test_web_port_from_the_egg():
    assert egg_web_port(SimpleNamespace(config=json.dumps({"web": {"port": 8080}}))) == 8080
    assert (
        egg_web_port(SimpleNamespace(config=json.dumps({"web": {"port_env": "SERVER_PORT"}})))
        is None
    )
