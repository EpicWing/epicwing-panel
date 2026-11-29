"""Marketplace 2.0: submissions with review, versions, trust level and the template of a server.

Numbered 0032 because 0031 (card backgrounds) lives on another branch. When both are
merged, point down_revision to "0031".
"""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing rows are installed catalog packages: approved and verified.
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

    # Servers that already run the egg of an installed package belong to that template.
    # Which version they were made from is unknown, so they count as up to date.
    op.execute(
        """
        UPDATE servers SET
            template_id = (
                SELECT p.id FROM marketplace_packages p WHERE p.egg_id = servers.egg_id
            ),
            template_version = (
                SELECT p.version FROM marketplace_packages p WHERE p.egg_id = servers.egg_id
            )
        WHERE template_id IS NULL
          AND egg_id IN (SELECT egg_id FROM marketplace_packages WHERE egg_id IS NOT NULL)
        """
    )


def downgrade() -> None:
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
    for column in (
        "review_note",
        "reviewed_at",
        "reviewed_by",
        "submitted_by",
        "icon",
        "description",
        "trust",
        "status",
        "source",
    ):
        op.drop_column("marketplace_packages", column)
