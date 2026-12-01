"""Web hosting: domains of servers and the web settings of a node.

Both are new tables, existing rows are not touched. A node without a row in
node_web_settings has web hosting off and works as before.
"""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "node_web_settings",
        sa.Column(
            "node_id",
            sa.Uuid(),
            sa.ForeignKey("nodes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("web_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("web_ipv4", sa.String(15)),
        sa.Column("web_ipv6", sa.String(45)),
        sa.Column("acme_email", sa.String(254)),
        sa.Column("acme_ca", sa.String(16), nullable=False, server_default="production"),
        sa.Column("proxy_status", sa.String(32)),
        sa.Column("proxy_version", sa.String(255)),
        sa.Column("proxy_last_sync_at", sa.DateTime(timezone=True)),
        sa.Column("proxy_last_error", sa.String(1024)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )

    op.create_table(
        "server_domains",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "server_id",
            sa.Uuid(),
            sa.ForeignKey("servers.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("domain", sa.String(253), nullable=False),
        sa.Column("target_port", sa.Integer(), nullable=False),
        sa.Column("redirect_http", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "redirect_to",
            sa.Uuid(),
            sa.ForeignKey("server_domains.id", ondelete="SET NULL"),
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending_dns"),
        sa.Column("verify_token", sa.String(64)),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("cert_not_after", sa.DateTime(timezone=True)),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(1024)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.CheckConstraint("domain = lower(domain)", name="ck_server_domains_lowercase"),
        sa.CheckConstraint(
            "target_port BETWEEN 1 AND 65535", name="ck_server_domains_target_port"
        ),
        sa.CheckConstraint(
            "status IN ('pending_dns', 'pending_cert', 'active', 'error', 'disabled')",
            name="ck_server_domains_status",
        ),
    )
    # Unique across the whole panel: a domain belongs to exactly one server.
    op.create_index("uq_server_domains_domain", "server_domains", ["domain"], unique=True)
    op.create_index("ix_server_domains_status", "server_domains", ["status"])


def downgrade() -> None:
    op.drop_index("ix_server_domains_status", table_name="server_domains")
    op.drop_index("uq_server_domains_domain", table_name="server_domains")
    op.drop_table("server_domains")
    op.drop_table("node_web_settings")
