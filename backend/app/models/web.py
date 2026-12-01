"""Web hosting: the web settings of a node and the domains of servers."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    false,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

DOMAIN_STATUSES = ("pending_dns", "pending_cert", "active", "error", "disabled")


class NodeWebSettings(Base):
    """Web hosting on one node. No row means web hosting is off."""

    __tablename__ = "node_web_settings"

    node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True
    )
    web_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Public addresses the domains must point to.
    web_ipv4: Mapped[str | None] = mapped_column(String(15))
    web_ipv6: Mapped[str | None] = mapped_column(String(45))
    # The agent reads the ACME account from its policy.json. The panel keeps the
    # intended values and compares them with what the agent reports.
    acme_email: Mapped[str | None] = mapped_column(String(254))
    acme_ca: Mapped[str] = mapped_column(
        String(16), default="production", server_default="production"
    )
    # Last known state of the proxy on the node, see services/web_sync.py.
    proxy_status: Mapped[str | None] = mapped_column(String(32))
    proxy_version: Mapped[str | None] = mapped_column(String(255))
    proxy_last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Raw error text of the agent, for administrators only.
    proxy_last_error: Mapped[str | None] = mapped_column(String(1024))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ServerDomain(Base):
    """A domain that the node's proxy sends to a port of a web server."""

    __tablename__ = "server_domains"
    __table_args__ = (
        CheckConstraint("domain = lower(domain)", name="ck_server_domains_lowercase"),
        CheckConstraint("target_port BETWEEN 1 AND 65535", name="ck_server_domains_target_port"),
        CheckConstraint(
            "status IN ('pending_dns', 'pending_cert', 'active', 'error', 'disabled')",
            name="ck_server_domains_status",
        ),
        Index("uq_server_domains_domain", "domain", unique=True),
        Index("ix_server_domains_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    server_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), index=True
    )
    # Lower case, international names as Punycode.
    domain: Mapped[str] = mapped_column(String(253))
    target_port: Mapped[int] = mapped_column(Integer)
    redirect_http: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    redirect_to: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("server_domains.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default="pending_dns")
    # Reserved for a TXT check in a later version, unused in 0.4.0.
    verify_token: Mapped[str | None] = mapped_column(String(64))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cert_not_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
