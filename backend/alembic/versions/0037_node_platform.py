"""Platform of a node: linux (Docker) or windows (process engine).

Revision ID: 0037
Revises: 0036
"""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("nodes")}
    if "platform" not in columns:
        op.add_column(
            "nodes",
            sa.Column("platform", sa.String(16), nullable=False, server_default="linux"),
        )


def downgrade() -> None:
    op.drop_column("nodes", "platform")
