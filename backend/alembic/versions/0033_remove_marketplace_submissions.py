"""Removes the Marketplace 2.0 tables and columns again.

The feature (submissions with review, versions, trust levels, template link on
servers) was taken out before a release. 0032 stays in place because databases
already ran it; this migration undoes exactly what 0032 created. The plain
marketplace (marketplace_packages with its original columns) is not touched.
"""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

PACKAGE_COLUMNS = (
    "review_note",
    "reviewed_at",
    "reviewed_by",
    "submitted_by",
    "icon",
    "description",
    "trust",
    "status",
    "source",
)


def upgrade() -> None:
    op.drop_index("ix_servers_template_id", table_name="servers")
    op.drop_constraint("fk_servers_template_id", "servers", type_="foreignkey")
    op.drop_column("servers", "template_version")
    op.drop_column("servers", "template_id")
    op.drop_table("marketplace_versions")
    op.drop_constraint(
        "fk_marketplace_packages_reviewed_by", "marketplace_packages", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_marketplace_packages_submitted_by", "marketplace_packages", type_="foreignkey"
    )
    for column in PACKAGE_COLUMNS:
        op.drop_column("marketplace_packages", column)


def downgrade() -> None:
    # Recreates the structure of 0032. The data of those columns is gone; existing
    # packages get the 0032 defaults (catalog, approved, verified) again.
    op.add_column(
        "marketplace_packages", sa.Column("source", sa.String(16), server_default="catalog")
    )
    op.add_column(
        "marketplace_packages", sa.Column("status", sa.String(16), server_default="approved")
    )
    op.add_column(
        "marketplace_packages", sa.Column("trust", sa.String(16), server_default="verified")
    )
    op.add_column("marketplace_packages", sa.Column("description", sa.String(255)))
    op.add_column("marketplace_packages", sa.Column("icon", sa.String(32)))
    op.add_column("marketplace_packages", sa.Column("submitted_by", sa.Uuid()))
    op.add_column("marketplace_packages", sa.Column("reviewed_by", sa.Uuid()))
    op.add_column("marketplace_packages", sa.Column("reviewed_at", sa.DateTime(timezone=True)))
    op.add_column("marketplace_packages", sa.Column("review_note", sa.String(500)))
    op.create_foreign_key(
        "fk_marketplace_packages_submitted_by",
        "marketplace_packages",
        "users",
        ["submitted_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_marketplace_packages_reviewed_by",
        "marketplace_packages",
        "users",
        ["reviewed_by"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "marketplace_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "entry_id",
            sa.Uuid(),
            sa.ForeignKey("marketplace_packages.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("version", sa.String(48), nullable=False),
        sa.Column("changelog", sa.String(1000), nullable=False, server_default=""),
        sa.Column("egg", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(16), nullable=False, server_default="submitted"),
        sa.Column("submitted_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "submitted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("reviewed_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("review_note", sa.String(500)),
        sa.UniqueConstraint("entry_id", "version", name="uq_marketplace_versions_entry_version"),
    )

    op.add_column("servers", sa.Column("template_id", sa.Uuid()))
    op.add_column("servers", sa.Column("template_version", sa.String(48)))
    op.create_foreign_key(
        "fk_servers_template_id",
        "servers",
        "marketplace_packages",
        ["template_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_servers_template_id", "servers", ["template_id"])
