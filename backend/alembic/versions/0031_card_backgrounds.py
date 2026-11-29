"""Card backgrounds: a motif per egg, a choice per server and uploaded images."""

import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("eggs", sa.Column("card_background", sa.Text(), nullable=True))
    # Existing servers get "auto": the egg motif or the neutral default.
    op.add_column(
        "servers",
        sa.Column("card_background_mode", sa.String(8), nullable=False, server_default="auto"),
    )
    op.add_column("servers", sa.Column("card_background_key", sa.String(64), nullable=True))
    op.add_column("servers", sa.Column("card_background_image", sa.String(64), nullable=True))
    op.create_table(
        "server_card_images",
        sa.Column("server_id", sa.Uuid(), nullable=False),
        sa.Column("content_type", sa.String(length=32), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["server_id"], ["servers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("server_id"),
    )


def downgrade() -> None:
    op.drop_table("server_card_images")
    op.drop_column("servers", "card_background_image")
    op.drop_column("servers", "card_background_key")
    op.drop_column("servers", "card_background_mode")
    op.drop_column("eggs", "card_background")
