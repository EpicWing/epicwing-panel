"""Java eggs leave 20 % of the memory limit outside the heap.

Eggs that start Java with -XX:MaxRAMPercentage=95.0 or -Xmx{{SERVER_MEMORY}}M
(the whole limit) get -XX:MaxRAMPercentage=80.0. With swap off, that left too
little room for Metaspace and direct buffers, so a busy server could be killed
with exit code 137. Only eggs change: servers keep their own
startup command, so nothing running is touched.
"""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


REPLACEMENTS = (
    ("MaxRAMPercentage=95.0", "MaxRAMPercentage=80.0"),
    ("-Xmx{{SERVER_MEMORY}}M", "-XX:MaxRAMPercentage=80.0"),
)


def upgrade() -> None:
    for old, new in REPLACEMENTS:
        op.execute(
            sa.text(
                "UPDATE eggs SET startup = replace(startup, :old, :new) WHERE startup LIKE :pattern"
            ).bindparams(old=old, new=new, pattern=f"%{old}%")
        )


def downgrade() -> None:
    # Not reversible: eggs that already used 80 % cannot be told apart.
    pass
