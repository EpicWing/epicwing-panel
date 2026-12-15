"""Deleted servers stay for some days and can be restored.

Only a new column, NULL means not deleted. Existing servers are not touched.

Test builds of 1.0 ran this migration as revision 0035, before 0.5.1 took that
number. Those databases already have the column, so it is only added when missing.
"""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "deleted_at" not in {c["name"] for c in inspector.get_columns("servers")}:
        op.add_column("servers", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    if "ix_servers_deleted_at" not in {i["name"] for i in inspector.get_indexes("servers")}:
        op.create_index("ix_servers_deleted_at", "servers", ["deleted_at"])


def downgrade() -> None:
    # An older panel does not know the column: deleted servers show up as stopped again.
    op.drop_index("ix_servers_deleted_at", table_name="servers")
    op.drop_column("servers", "deleted_at")
