import json

from sqlalchemy import select

from app.models import Egg, EggVariable
from app.seed_eggs import seed


def test_seed_adds_the_bundled_eggs_once(db_session):
    first = seed(db_session)
    assert "Generic/Static Website" in first
    assert seed(db_session) == []
    egg = db_session.scalar(select(Egg).where(Egg.name == "Static Website"))
    assert egg is not None
    assert "{{SERVER_PORT}}" in egg.startup


def test_seeded_unturned_keeps_its_variables(db_session):
    seed(db_session)
    egg = db_session.scalar(select(Egg).where(Egg.name == "Unturned"))
    names = {
        v.env_variable
        for v in db_session.scalars(select(EggVariable).where(EggVariable.egg_id == egg.id))
    }
    assert {"GSLT", "SRV_NAME", "SRV_ID"} <= names


def test_seeded_web_egg_is_for_web_hosting(db_session):
    seed(db_session)
    egg = db_session.scalar(select(Egg).where(Egg.name == "Website with HTTPS"))
    assert json.loads(egg.config)["web"] == {"port_env": "SERVER_PORT", "proto": "http"}
    assert egg.docker_image == "ghcr.io/ptero-eggs/yolks:python_3.12"
    # The plain static website stays a normal server with a published port.
    plain = db_session.scalar(select(Egg).where(Egg.name == "Static Website"))
    assert "web" not in json.loads(plain.config or "{}")
