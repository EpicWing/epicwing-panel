import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0035_java_heap_80.py"


def _load():
    spec = importlib.util.spec_from_file_location("java_heap_80", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_only_eggs_with_95_percent_change():
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE eggs (name TEXT, startup TEXT)"))
        conn.execute(sa.text("CREATE TABLE servers (name TEXT, startup TEXT)"))
        conn.execute(
            sa.text(
                "INSERT INTO eggs VALUES "
                "('paper', 'java -Xms128M -XX:MaxRAMPercentage=95.0 -jar s.jar'), "
                "('own', 'java -Xmx6G -jar s.jar'), ('node', 'node index.js'), "
                "('velocity', 'java -Xms128M -Xmx{{SERVER_MEMORY}}M -jar v.jar')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO servers VALUES ('smp', 'java -XX:MaxRAMPercentage=95.0 -jar s.jar')"
            )
        )
        module = _load()
        module.op = Operations(MigrationContext.configure(conn))
        module.upgrade()
        eggs = dict(conn.execute(sa.text("SELECT name, startup FROM eggs")).all())
        server = conn.execute(sa.text("SELECT startup FROM servers")).scalar_one()
    assert eggs["paper"] == "java -Xms128M -XX:MaxRAMPercentage=80.0 -jar s.jar"
    assert eggs["own"] == "java -Xmx6G -jar s.jar"
    assert eggs["node"] == "node index.js"
    assert eggs["velocity"] == "java -Xms128M -XX:MaxRAMPercentage=80.0 -jar v.jar"
    assert "MaxRAMPercentage=95.0" in server
