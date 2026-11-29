import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class InstalledPackage(Base):
    """A template of this panel, backed by an egg.

    Either a package from an allowed catalog (source "catalog", always approved and
    verified) or a template that someone submitted in the panel (source "panel"). A
    submission only gets an egg when the team approves it. The columns added with
    Marketplace 2.0 are nullable; None means the old behaviour (catalog, approved, verified).
    """

    __tablename__ = "marketplace_packages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    package_id: Mapped[str] = mapped_column(String(63), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    # The newest approved version. For a submission that was never approved: the submitted one.
    version: Mapped[str] = mapped_column(String(48))
    category: Mapped[str] = mapped_column(String(32))
    repository: Mapped[str] = mapped_column(String(201))
    commit: Mapped[str] = mapped_column(String(40))
    egg_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("eggs.id", ondelete="SET NULL"))
    installed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    installed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    source: Mapped[str | None] = mapped_column(
        String(16), default="catalog", server_default="catalog"
    )
    # submitted, in_review, approved or rejected. Only approved entries are public.
    status: Mapped[str | None] = mapped_column(
        String(16), default="approved", server_default="approved"
    )
    # verified (checked by the team) or community.
    trust: Mapped[str | None] = mapped_column(
        String(16), default="verified", server_default="verified"
    )
    description: Mapped[str | None] = mapped_column(String(255))
    icon: Mapped[str | None] = mapped_column(String(32))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(500))


# The newer name. The class keeps its old name so existing imports keep working.
MarketplaceEntry = InstalledPackage


class MarketplaceVersion(Base):
    """One version of a template, with its own review."""

    __tablename__ = "marketplace_versions"
    __table_args__ = (
        UniqueConstraint("entry_id", "version", name="uq_marketplace_versions_entry_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    entry_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("marketplace_packages.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[str] = mapped_column(String(48))
    changelog: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    # The egg in Pterodactyl format, as JSON text.
    egg: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    status: Mapped[str] = mapped_column(String(16), default="submitted", server_default="submitted")
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(500))
