import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0036_deleted_servers.py"


def _upgrade(conn) -> None:
    spec = importlib.util.spec_from_file_location("deleted_servers_0036", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = Operations(MigrationContext.configure(conn))
    module.upgrade()


def _columns(conn) -> set[str]:
    return {c["name"] for c in sa.inspect(conn).get_columns("servers")}


def test_adds_the_column_once():
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE servers (id TEXT PRIMARY KEY)"))
        _upgrade(conn)
        assert "deleted_at" in _columns(conn)
        # A database from a 1.0 test build ran it already as 0035.
        _upgrade(conn)
        indexes = [i["name"] for i in sa.inspect(conn).get_indexes("servers")]
    assert indexes.count("ix_servers_deleted_at") == 1
