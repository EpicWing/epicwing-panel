"""Java eggs leave 20 % of the memory limit outside the heap.

Eggs that start Java with -XX:MaxRAMPercentage=95.0 get 80.0. With swap off,
95 % left too little room for Metaspace and direct buffers, so a busy server
could be killed with exit code 137. Only eggs change: servers keep their own
startup command, so nothing running is touched.
"""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE eggs SET startup = replace(startup, 'MaxRAMPercentage=95.0', 'MaxRAMPercentage=80.0') "
        "WHERE startup LIKE '%MaxRAMPercentage=95.0%'"
    )


def downgrade() -> None:
    # Not reversible: eggs that already used 80 % cannot be told apart.
    pass
