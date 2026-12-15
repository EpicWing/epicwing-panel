"""Deleted servers stay for some days and can be restored.

Only a new column, NULL means not deleted. Existing servers are not touched.
"""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("servers", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.create_index("ix_servers_deleted_at", "servers", ["deleted_at"])


def downgrade() -> None:
    # An older panel does not know the column: deleted servers show up as stopped again.
    op.drop_index("ix_servers_deleted_at", table_name="servers")
    op.drop_column("servers", "deleted_at")
