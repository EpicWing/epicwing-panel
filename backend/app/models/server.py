import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Allocation(Base):
    """IP and port on a node. Belongs to at most one server."""

    __tablename__ = "allocations"
    __table_args__ = (
        UniqueConstraint("node_id", "ip", "port", name="uq_allocations_node_ip_port"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), index=True
    )
    ip: Mapped[str] = mapped_column(String(45))
    port: Mapped[int] = mapped_column(Integer)
    server_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("servers.id", ondelete="SET NULL"), index=True
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Server(Base):
    __tablename__ = "servers"

    # The ID is later also used as the name of the data folder on the node.
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(255), default="")
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("nodes.id", ondelete="RESTRICT"), index=True
    )
    egg_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("eggs.id", ondelete="RESTRICT"), index=True
    )
    # Values from the egg, can be overridden per server.
    image: Mapped[str] = mapped_column(String(255))
    startup: Mapped[str] = mapped_column(String(2048), default="")
    memory_mb: Mapped[int] = mapped_column(Integer)
    cpus: Mapped[float] = mapped_column(Float)
    disk_mb: Mapped[int] = mapped_column(Integer)
    # 0 means unlimited backups.
    backup_limit: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Restart when the server ends on its own: off, crash (only a crash) or always.
    auto_restart: Mapped[str] = mapped_column(String(8), default="always", server_default="always")
    auto_restart_delay: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    auto_restart_max_failures: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    restart_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    restart_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_auto_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 'new' means: only created in the panel, nothing on the node yet. The other values
    # (installing, offline, starting, running, stopping, error) are set by the agent link.
    # Background of the server card: auto (from the egg), preset (card_background_key),
    # upload (own image in server_card_images) or default (neutral EpicWing background).
    card_background_mode: Mapped[str] = mapped_column(
        String(8), default="auto", server_default="auto"
    )
    card_background_key: Mapped[str | None] = mapped_column(String(64))
    # SHA-256 of the uploaded image, also used as the cache version in its URL.
    card_background_image: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="new")
    # The marketplace template the server was made from, and its version at that time.
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("marketplace_packages.id", ondelete="SET NULL"), index=True
    )
    template_version: Mapped[str | None] = mapped_column(String(48))
    last_error: Mapped[str | None] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ServerCardImage(Base):
    """The uploaded card background of a server, already scaled and re-encoded."""

    __tablename__ = "server_card_images"

    server_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True
    )
    content_type: Mapped[str] = mapped_column(String(32))
    data: Mapped[bytes] = mapped_column(LargeBinary)
    sha256: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ServerVariable(Base):
    __tablename__ = "server_variables"

    server_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True
    )
    env_variable: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Secret values are stored encrypted, which is longer than the plain text.
    value: Mapped[str] = mapped_column(String(8192), default="")


class ServerMember(Base):
    """A user with their own permissions on a server. The owner is not listed here."""

    __tablename__ = "server_members"
    __table_args__ = (
        UniqueConstraint("server_id", "user_id", name="uq_server_members_server_user"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    server_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ServerMemberPermission(Base):
    __tablename__ = "server_member_permissions"

    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("server_members.id", ondelete="CASCADE"), primary_key=True
    )
    permission: Mapped[str] = mapped_column(String(64), primary_key=True)


class ServerBackup(Base):
    """A backup of a server. The file is on the node, only the metadata is here."""

    __tablename__ = "server_backups"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    server_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(128))
    # running, ok or failed
    status: Mapped[str] = mapped_column(String(16), default="running")
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    sha256: Mapped[str | None] = mapped_column(String(64))
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    ignored: Mapped[str] = mapped_column(Text, default="", server_default="")
    error: Mapped[str | None] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Copy in the object storage: None (no copy), uploading, ok or failed.
    remote_state: Mapped[str | None] = mapped_column(String(16))
    remote_key: Mapped[str | None] = mapped_column(String(512))
    remote_upload_id: Mapped[str | None] = mapped_column(String(1024))
    remote_error: Mapped[str | None] = mapped_column(String(1024))
    # False when the archive is only in the object storage.
    local: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
