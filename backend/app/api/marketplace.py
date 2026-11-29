"""Marketplace: browse packages from allowed GitHub catalogs and install them as eggs.

Besides the catalogs, people can submit templates in the panel. A submission and each
new version of it wait for the team's review. Only approved templates are listed, and
only then the panel creates (or updates) their egg.
"""

import json
import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.eggs import _insert_egg, _variable_rows
from app.api.servers import create_server_record
from app.db import get_db
from app.models import (
    Allocation,
    Egg,
    EggVariable,
    InstalledPackage,
    MarketplaceVersion,
    Nest,
    Node,
    Server,
    User,
)
from app.schemas.egg import EggCreate
from app.schemas.marketplace import (
    CONTENT,
    INSTALLABLE,
    LEGACY_CATEGORIES,
    MAX_EGG_BYTES,
    REVIEW_OPEN,
    ApproveIn,
    EntryUpdate,
    IndexEntry,
    Manifest,
    RejectIn,
    SubmissionIn,
    VersionIn,
    is_newer,
    version_tuple,
)
from app.schemas.server import ServerCreate, ServerOut
from app.security.permissions import AdminAuth
from app.security.sessions import AuthContext, CurrentAuth
from app.services import audit, eggio
from app.services import marketplace as market
from app.services import startup as startup_service

router = APIRouter(prefix="/marketplace", tags=["marketplace"])

DbSession = Annotated[Session, Depends(get_db)]

DEFAULT_NEST = "Marketplace"
# Pseudo catalog name for templates that were submitted in this panel.
PANEL = "panel"


class PackageOut(BaseModel):
    id: str
    name: str
    description: str
    version: str
    author: str
    category: str
    repository: str
    license: str
    tags: list[str]
    game: str | None
    loaders: list[str]
    game_versions: list[str]
    downloads: int | None
    updated_at: str | None
    registry: str
    commit: str
    installable: bool
    installed: bool
    update_available: bool
    source: str = "catalog"
    trust: str = "verified"
    icon: str | None = None
    entry_id: uuid.UUID | None = None
    egg_id: uuid.UUID | None = None
    servers: int | None = None


class InstalledOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    package_id: str
    name: str
    version: str
    category: str
    repository: str
    commit: str
    egg_id: uuid.UUID | None
    installed_at: datetime
    source: str | None = None
    trust: str | None = None
    icon: str | None = None
    description: str | None = None
    servers: int = 0
    warnings: list[str] = []
    latest_version: str | None = None


class Facet(BaseModel):
    value: str
    count: int


class CatalogOut(BaseModel):
    registries: list[str]
    total: int
    tag_options: list[Facet]
    author_options: list[Facet]
    game_options: list[Facet]
    loader_options: list[Facet]
    version_options: list[Facet]
    category_options: list[Facet]
    packages: list[PackageOut]
    installed: list[InstalledOut]
    errors: list[str]


class PackageRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    registry: str
    package_id: str


class InstallIn(PackageRef):
    nest_id: uuid.UUID | None = None


class PreviewVariable(BaseModel):
    env_variable: str
    name: str
    default_value: str
    secret: bool


class PreviewOut(BaseModel):
    name: str
    description: str
    version: str
    author: str
    license: str
    category: str
    repository: str
    commit: str
    docker_image: str
    startup: str
    stop_command: str
    install_script: str
    variables: list[PreviewVariable]
    warnings: list[str]


def _load(registry: str, package_id: str) -> tuple[IndexEntry, Manifest]:
    try:
        entry = next((e for e in market.fetch_catalog(registry) if e.id == package_id), None)
        if entry is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Package not found in this catalog.")
        return entry, market.fetch_manifest(entry)
    except market.MarketplaceError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None


def _import(raw: dict[str, Any]) -> tuple[dict, str, list[str]]:
    try:
        return eggio.import_egg(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _fetch_egg(entry: IndexEntry, manifest: Manifest) -> dict[str, Any]:
    if manifest.category not in INSTALLABLE or manifest.egg is None:
        raise HTTPException(422, "Packages of this category cannot be installed yet.")
    try:
        return market.fetch_egg(entry, manifest)
    except market.MarketplaceError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None


def _prepare(entry: IndexEntry, manifest: Manifest) -> tuple[dict, str, list[str]]:
    """The egg fields of a package, ready for EggCreate, plus its config and hints."""
    return _import(_fetch_egg(entry, manifest))


def _egg_create(nest_id: uuid.UUID, fields: dict, warnings: list[str]) -> EggCreate:
    try:
        create = EggCreate(nest_id=nest_id, **fields)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        reason = first["msg"].removeprefix("Value error, ")
        raise HTTPException(422, f"The egg is invalid ({where}): {reason}") from None
    unknown = startup_service.unknown(create.startup, [v.env_variable for v in create.variables])
    if unknown:
        warnings.append(f"Placeholders in the start command that are not replaced: {unknown}.")
    return create


def _nest_for(db: Session, nest_id: uuid.UUID | None) -> Nest:
    if nest_id is not None:
        nest = db.get(Nest, nest_id)
        if nest is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Nest not found.")
        return nest
    nest = db.scalar(select(Nest).where(Nest.name == DEFAULT_NEST))
    if nest is None:
        nest = Nest(name=DEFAULT_NEST, description="Packages from the marketplace")
        db.add(nest)
        db.flush()
    return nest


MAX_FACETS = 60


def _haystack(entry: Any) -> str:
    return f"{entry.name} {entry.description} {entry.author} {' '.join(entry.tags)}".lower()


def _by_name(row: tuple[str, Any]) -> tuple[str, str]:
    return (row[1].name.lower(), row[1].id)


def _by_downloads(row: tuple[str, Any]) -> int:
    return row[1].downloads or 0


def _by_date(row: tuple[str, Any]) -> str:
    return row[1].updated_at or ""


SORT_KEYS = {"name": _by_name, "popular": _by_downloads, "newest": _by_date}


def _version_key(value: str) -> tuple[tuple[int, int | str], ...]:
    parts = value.replace("+", ".").replace("-", ".").split(".")
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts)


def _version_facets(values: list[str]) -> list[Facet]:
    counts = Counter(values)
    ranked = sorted(counts, key=_version_key, reverse=True)
    return [Facet(value=v, count=counts[v]) for v in ranked[:MAX_FACETS]]


def _facets(values: list[str]) -> list[Facet]:
    ranked = sorted(Counter(values).items(), key=lambda item: (-item[1], item[0].lower()))
    return [Facet(value=value, count=count) for value, count in ranked[:MAX_FACETS]]


@dataclass
class LocalEntry:
    """An approved panel template, shaped like a catalog entry so one filter serves both."""

    record: InstalledPackage
    id: str
    name: str
    description: str
    version: str
    author: str
    category: str
    downloads: int | None
    updated_at: str | None
    repo: str = ""
    license: str = ""
    commit: str = ""
    game: str | None = None
    tags: list[str] = field(default_factory=list)
    loaders: list[str] = field(default_factory=list)
    game_versions: list[str] = field(default_factory=list)


def _is_catalog(record: InstalledPackage) -> bool:
    return (record.source or "catalog") == "catalog"


def _status(record: InstalledPackage) -> str:
    return record.status or "approved"


def _trust(record: InstalledPackage) -> str:
    return record.trust or "verified"


def _server_counts(db: Session) -> dict[uuid.UUID, int]:
    rows = db.execute(
        select(Server.template_id, func.count())
        .where(Server.template_id.is_not(None))
        .group_by(Server.template_id)
    )
    return {template_id: count for template_id, count in rows}


def _person(user: User | None) -> str:
    if user is None:
        return "Community"
    return user.display_name or user.email.split("@", 1)[0]


def _local_entries(db: Session, counts: dict[uuid.UUID, int]) -> list[LocalEntry]:
    records = db.scalars(
        select(InstalledPackage).where(
            InstalledPackage.source == PANEL,
            InstalledPackage.status == "approved",
            InstalledPackage.egg_id.is_not(None),
        )
    )
    entries = []
    for record in records:
        when = record.reviewed_at or record.installed_at
        entries.append(
            LocalEntry(
                record=record,
                id=record.package_id,
                name=record.name,
                description=record.description or "",
                version=record.version,
                author=_person(db.get(User, record.submitted_by) if record.submitted_by else None),
                category=record.category,
                downloads=counts.get(record.id, 0),
                updated_at=when.date().isoformat() if when else None,
            )
        )
    return entries


@router.get("")
def catalog(
    _auth: AdminAuth,
    db: DbSession,
    q: Annotated[str, Query(max_length=64)] = "",
    category: Annotated[str, Query(max_length=32)] = "",
    tag: Annotated[list[str] | None, Query(max_length=8)] = None,
    author: Annotated[str, Query(max_length=64)] = "",
    game: Annotated[str, Query(max_length=32)] = "",
    loader: Annotated[str, Query(max_length=24)] = "",
    version: Annotated[str, Query(max_length=24)] = "",
    trust: Annotated[str, Query(pattern="^(verified|community)?$")] = "",
    sort: Annotated[str, Query(pattern="^(newest|popular|name)$")] = "newest",
    order: Annotated[str, Query(pattern="^(asc|desc)?$")] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    offset: Annotated[int, Query(ge=0)] = 0,
    refresh: bool = False,
) -> CatalogOut:
    """One page of the catalog. Only the catalog file is loaded, never single packages.

    Approved templates from this panel are listed next to the catalog packages.
    """
    all_records = list(db.scalars(select(InstalledPackage)))
    records = {p.package_id: p for p in all_records if _is_catalog(p)}
    counts = _server_counts(db)
    registries = market.registries()
    rows: list[tuple[str, Any]] = []
    errors: list[str] = []
    for registry in registries:
        try:
            rows.extend((registry, e) for e in market.fetch_catalog(registry, force=refresh))
        except market.MarketplaceError as exc:
            errors.append(f"{registry}: {exc}")
    # The marketplace lists server templates only. Plugins, mods and modpacks stay out.
    rows = [row for row in rows if row[1].category not in CONTENT]
    # Newest version per package, before any filter, for the Installed tab.
    latest = {e.id: e.version for _reg, e in rows}
    rows.extend((PANEL, e) for e in _local_entries(db, counts))
    if trust == "verified":
        rows = [row for row in rows if row[0] != PANEL or _trust(row[1].record) == "verified"]
    elif trust == "community":
        rows = [row for row in rows if row[0] == PANEL and _trust(row[1].record) == "community"]
    needle = q.strip().lower()
    if needle:
        rows = [row for row in rows if needle in _haystack(row[1])]
    # Counted before the type filter, so the sidebar shows every type.
    category_options = _facets([e.category for _reg, e in rows])
    if category:
        wanted = LEGACY_CATEGORIES.get(category, category)
        rows = [row for row in rows if row[1].category == wanted]
    # The choices for the filters come from the rows before the tag and author filter,
    # so the person can still change their mind.
    tag_options = _facets([t for _reg, e in rows for t in set(e.tags)])
    author_options = _facets([e.author for _reg, e in rows])
    game_options = _facets([e.game for _reg, e in rows if e.game])
    loader_options = _facets([x for _reg, e in rows for x in e.loaders])
    version_options = _version_facets([x for _reg, e in rows for x in e.game_versions])
    for wanted in {t.strip().lower() for t in tag or []}:
        rows = [row for row in rows if wanted in row[1].tags]
    if author.strip():
        rows = [row for row in rows if row[1].author.lower() == author.strip().lower()]
    if game.strip():
        rows = [row for row in rows if row[1].game == game.strip().lower()]
    if loader.strip():
        rows = [row for row in rows if loader.strip().lower() in row[1].loaders]
    if version.strip():
        rows = [row for row in rows if version.strip() in row[1].game_versions]
    # Equal values keep the order by name, because Python's sort is stable.
    rows.sort(key=_by_name)
    descending = order == "desc" if order else sort != "name"
    rows.sort(key=SORT_KEYS[sort], reverse=descending)
    packages = []
    for registry, entry in rows[offset : offset + limit]:
        if registry == PANEL:
            record = entry.record
            packages.append(
                PackageOut(
                    id=entry.id,
                    name=entry.name,
                    description=entry.description,
                    version=entry.version,
                    author=entry.author,
                    category=entry.category,
                    repository="",
                    license="",
                    tags=[],
                    game=None,
                    loaders=[],
                    game_versions=[],
                    downloads=None,
                    updated_at=entry.updated_at,
                    registry=PANEL,
                    commit="",
                    installable=True,
                    installed=True,
                    update_available=False,
                    source=PANEL,
                    trust=_trust(record),
                    icon=record.icon,
                    entry_id=record.id,
                    egg_id=record.egg_id,
                    servers=entry.downloads,
                )
            )
            continue
        have = records.get(entry.id)
        packages.append(
            PackageOut(
                id=entry.id,
                name=entry.name,
                description=entry.description,
                version=entry.version,
                author=entry.author,
                category=entry.category,
                repository=entry.repo,
                license=entry.license,
                tags=entry.tags,
                game=entry.game,
                loaders=entry.loaders,
                game_versions=entry.game_versions,
                downloads=entry.downloads,
                updated_at=entry.updated_at,
                registry=registry,
                commit=entry.commit,
                installable=entry.category in INSTALLABLE,
                installed=have is not None,
                update_available=have is not None and have.version != entry.version,
                entry_id=have.id if have else None,
                egg_id=have.egg_id if have else None,
                servers=counts.get(have.id, 0) if have else None,
            )
        )
    installed = []
    for record in all_records:
        if not _is_catalog(record) and (_status(record) != "approved" or record.egg_id is None):
            continue
        out = _installed_out(record, counts)
        out.latest_version = latest.get(record.package_id) if _is_catalog(record) else None
        installed.append(out)
    return CatalogOut(
        registries=registries,
        total=len(rows),
        tag_options=tag_options,
        author_options=author_options,
        game_options=game_options,
        loader_options=loader_options,
        version_options=version_options,
        category_options=category_options,
        packages=packages,
        installed=installed,
        errors=errors,
    )


def _installed_out(record: InstalledPackage, counts: dict[uuid.UUID, int]) -> InstalledOut:
    out = InstalledOut.model_validate(record)
    out.source = record.source or "catalog"
    out.trust = _trust(record)
    out.servers = counts.get(record.id, 0)
    return out


def _preview_out(
    fields: dict, warnings: list[str], meta: dict[str, str], commit: str = ""
) -> "PreviewOut":
    return PreviewOut(
        name=fields["name"],
        description=meta.get("description", ""),
        version=meta.get("version", ""),
        author=meta.get("author", ""),
        license=meta.get("license", ""),
        category=meta.get("category", ""),
        repository=meta.get("repository", ""),
        commit=commit,
        docker_image=fields["docker_image"],
        startup=fields["startup"],
        stop_command=fields["stop_command"],
        install_script=fields["install_script"],
        variables=[
            PreviewVariable(
                env_variable=v["env_variable"],
                name=v["name"],
                default_value=v["default_value"],
                secret=bool(v.get("secret")),
            )
            for v in fields["variables"]
        ],
        warnings=warnings,
    )


@router.post("/preview")
def preview(body: PackageRef, _auth: AdminAuth, db: DbSession) -> PreviewOut:
    """Shows what a package would install, without installing anything."""
    if body.registry == PANEL:
        record = db.scalar(
            select(InstalledPackage).where(
                InstalledPackage.package_id == body.package_id, InstalledPackage.source == PANEL
            )
        )
        version = _approved_version(db, record) if record else None
        if record is None or version is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found.")
        fields, _config, warnings = _import(json.loads(version.egg))
        meta = {
            "description": record.description or "",
            "version": record.version,
            "author": _person(db.get(User, record.submitted_by) if record.submitted_by else None),
            "category": record.category,
        }
        return _preview_out(fields, warnings, meta)
    entry, manifest = _load(body.registry, body.package_id)
    fields, _config, warnings = _prepare(entry, manifest)
    meta = {
        "description": manifest.description,
        "version": manifest.version,
        "author": manifest.author,
        "license": manifest.license,
        "category": manifest.category,
        "repository": manifest.repository,
    }
    return _preview_out(fields, warnings, meta, entry.commit)


@router.post("/install", status_code=status.HTTP_201_CREATED)
def install(body: InstallIn, request: Request, auth: AdminAuth, db: DbSession) -> InstalledOut:
    if db.scalar(select(InstalledPackage.id).where(InstalledPackage.package_id == body.package_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "This package is already installed.")
    if body.registry == PANEL:
        raise HTTPException(status.HTTP_409_CONFLICT, "This template is already installed.")
    entry, manifest = _load(body.registry, body.package_id)
    raw = _fetch_egg(entry, manifest)
    fields, config, warnings = _import(raw)
    nest = _nest_for(db, body.nest_id)
    create = _egg_create(nest.id, fields, warnings)
    egg = _insert_egg(create, config, request, auth, db, "marketplace.install")
    record = InstalledPackage(
        package_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        category=manifest.category,
        repository=manifest.repository,
        commit=entry.commit,
        egg_id=egg.id,
        installed_by=auth.user.id,
        source="catalog",
        status="approved",
        trust="verified",
        description=manifest.description,
    )
    db.add(record)
    db.flush()
    _record_catalog_version(db, record, raw, auth.user.id)
    db.commit()
    out = _installed_out(record, {})
    out.warnings = warnings
    return out


def _record_catalog_version(
    db: Session, record: InstalledPackage, raw: dict[str, Any], user_id: uuid.UUID
) -> None:
    """Keeps the history of a catalog package. The catalog was reviewed by the team."""
    exists = db.scalar(
        select(MarketplaceVersion.id).where(
            MarketplaceVersion.entry_id == record.id,
            MarketplaceVersion.version == record.version,
        )
    )
    if exists:
        return
    now = datetime.now(UTC)
    db.add(
        MarketplaceVersion(
            entry_id=record.id,
            version=record.version,
            egg=json.dumps(raw),
            status="approved",
            submitted_by=user_id,
            submitted_at=now,
            reviewed_by=user_id,
            reviewed_at=now,
        )
    )


def _locate(record: InstalledPackage) -> tuple[str, IndexEntry]:
    """The catalog and the current entry of an installed package."""
    for registry in market.registries():
        try:
            entries = market.fetch_catalog(registry)
        except market.MarketplaceError:
            continue
        for entry in entries:
            if entry.id == record.package_id and entry.repo.lower() == record.repository.lower():
                return registry, entry
    raise HTTPException(
        status.HTTP_404_NOT_FOUND, "The package is no longer in an allowed catalog."
    )


@router.post("/installed/{record_id}/update")
def update_package(
    record_id: uuid.UUID, request: Request, auth: AdminAuth, db: DbSession
) -> InstalledOut:
    """Brings the egg of a package to the version in the catalog.

    Existing servers keep their image and start command. New servers and reinstalls
    use the new version. The values of the servers stay, they are stored per server.
    """
    record = db.get(InstalledPackage, record_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Package not found.")
    if not _is_catalog(record):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Templates from the panel get new versions through the review.",
        )
    registry, current = _locate(record)
    if current.version == record.version and current.commit == record.commit:
        raise HTTPException(status.HTTP_409_CONFLICT, "This package is already up to date.")
    egg = db.get(Egg, record.egg_id) if record.egg_id else None
    if egg is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The egg of this package was deleted. Remove the package and install it again.",
        )
    entry, manifest = _load(registry, current.id)
    raw = _fetch_egg(entry, manifest)
    fields, config, warnings = _import(raw)
    _rewrite_egg(db, egg, fields, config, warnings)
    old_version = record.version
    record.version = manifest.version
    record.commit = entry.commit
    record.name = manifest.name
    record.description = manifest.description
    _record_catalog_version(db, record, raw, auth.user.id)
    db.commit()
    audit.record(
        db,
        "marketplace.update",
        actor_id=auth.user.id,
        target_type="marketplace_package",
        target_id=str(record.id),
        ip=audit.client_ip(request),
        details={"package": record.package_id, "from": old_version, "to": record.version},
    )
    db.commit()
    out = _installed_out(record, _server_counts(db))
    out.warnings = warnings
    out.latest_version = record.version
    return out


def _rewrite_egg(db: Session, egg: Egg, fields: dict, config: str, warnings: list[str]) -> None:
    """Brings an egg to a new version of its template. The name and nest stay."""
    update = _egg_create(egg.nest_id, fields, warnings)
    egg.description = update.description
    egg.docker_image = update.docker_image
    egg.startup = update.startup
    egg.stop_command = update.stop_command
    egg.install_script = update.install_script
    egg.config = config
    db.execute(delete(EggVariable).where(EggVariable.egg_id == egg.id))
    db.add_all(_variable_rows(egg.id, update.variables))


@router.delete("/installed/{record_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(record_id: uuid.UUID, request: Request, auth: AdminAuth, db: DbSession) -> None:
    record = db.get(InstalledPackage, record_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Package not found.")
    if record.egg_id is not None:
        in_use = db.scalar(
            select(func.count()).select_from(Server).where(Server.egg_id == record.egg_id)
        )
        if in_use:
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"{in_use} server(s) still use the egg of this package."
            )
        db.execute(delete(Egg).where(Egg.id == record.egg_id))
    name, package_id = record.name, record.package_id
    db.delete(record)
    db.commit()
    audit.record(
        db,
        "marketplace.remove",
        actor_id=auth.user.id,
        target_type="marketplace_package",
        target_id=str(record_id),
        ip=audit.client_ip(request),
        details={"name": name, "package": package_id},
    )


# --- Submissions ---


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version: str
    changelog: str
    status: str
    submitted_at: datetime
    reviewed_at: datetime | None
    review_note: str | None


class SubmissionOut(BaseModel):
    id: uuid.UUID
    name: str
    category: str
    description: str
    icon: str | None
    status: str
    trust: str
    version: str
    review_note: str | None
    submitted_at: datetime
    versions: list[VersionOut]


class ReviewItem(BaseModel):
    id: uuid.UUID
    entry_id: uuid.UUID
    name: str
    category: str
    description: str
    icon: str | None
    trust: str
    version: str
    current_version: str | None
    changelog: str
    status: str
    submitted_by: str
    submitted_at: datetime
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_note: str | None
    preview: PreviewOut | None
    problem: str | None = None


class EntryOut(BaseModel):
    id: uuid.UUID
    name: str
    category: str
    description: str
    icon: str | None
    status: str
    trust: str
    version: str


def _slug(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:48].strip("-")
    return text or "template"


def _free_package_id(db: Session, name: str) -> str:
    # Prefixed, so a panel template never takes the id of a catalog package.
    base = f"{PANEL}-{_slug(name)}"
    candidate, number = base, 2
    while db.scalar(select(InstalledPackage.id).where(InstalledPackage.package_id == candidate)):
        candidate = f"{base}-{number}"
        number += 1
    return candidate


def _check_egg(raw: dict[str, Any]) -> str:
    """The egg as JSON text, after making sure the panel can use it."""
    text = json.dumps(raw)
    if len(text.encode()) > MAX_EGG_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The egg file is too large.")
    fields, _config, warnings = _import(raw)
    # The same checks as a real import, with a placeholder nest.
    _egg_create(uuid.uuid4(), fields, warnings)
    return text


def _versions(db: Session, entry_id: uuid.UUID) -> list[MarketplaceVersion]:
    rows = db.scalars(select(MarketplaceVersion).where(MarketplaceVersion.entry_id == entry_id))
    return sorted(rows, key=lambda v: version_tuple(v.version), reverse=True)


def _approved_version(db: Session, record: InstalledPackage) -> MarketplaceVersion | None:
    return db.scalar(
        select(MarketplaceVersion).where(
            MarketplaceVersion.entry_id == record.id,
            MarketplaceVersion.version == record.version,
            MarketplaceVersion.status == "approved",
        )
    )


def _submission_out(db: Session, record: InstalledPackage) -> SubmissionOut:
    versions = _versions(db, record.id)
    first = min((v.submitted_at for v in versions), default=record.installed_at)
    return SubmissionOut(
        id=record.id,
        name=record.name,
        category=record.category,
        description=record.description or "",
        icon=record.icon,
        status=_status(record),
        trust=_trust(record),
        version=record.version,
        review_note=record.review_note,
        submitted_at=first,
        versions=[VersionOut.model_validate(v) for v in versions],
    )


def _own_entry(db: Session, auth: AuthContext, entry_id: uuid.UUID) -> InstalledPackage:
    record = db.get(InstalledPackage, entry_id)
    # Someone else's template looks like a missing one.
    if (
        record is None
        or record.source != PANEL
        or (record.submitted_by != auth.user.id and not auth.user.is_admin)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found.")
    return record


@router.get("/submissions")
def my_submissions(auth: CurrentAuth, db: DbSession) -> list[SubmissionOut]:
    """The templates the current person submitted, with the state of every version."""
    records = db.scalars(
        select(InstalledPackage)
        .where(InstalledPackage.source == PANEL, InstalledPackage.submitted_by == auth.user.id)
        .order_by(InstalledPackage.installed_at.desc())
    )
    return [_submission_out(db, r) for r in records]


@router.post("/submissions", status_code=status.HTTP_201_CREATED)
def submit(body: SubmissionIn, request: Request, auth: CurrentAuth, db: DbSession) -> SubmissionOut:
    """Hands in a new template. It stays hidden until the team approves it."""
    egg_text = _check_egg(body.egg)
    record = InstalledPackage(
        package_id=_free_package_id(db, body.name),
        name=body.name,
        version=body.version,
        category=body.category,
        repository="",
        commit="",
        source=PANEL,
        status="submitted",
        trust="community",
        description=body.description,
        icon=body.icon,
        submitted_by=auth.user.id,
    )
    db.add(record)
    db.flush()
    db.add(
        MarketplaceVersion(
            entry_id=record.id,
            version=body.version,
            changelog=body.changelog,
            egg=egg_text,
            status="submitted",
            submitted_by=auth.user.id,
        )
    )
    db.commit()
    audit.record(
        db,
        "marketplace.submit",
        actor_id=auth.user.id,
        target_type="marketplace_package",
        target_id=str(record.id),
        ip=audit.client_ip(request),
        details={"name": record.name, "version": body.version},
    )
    return _submission_out(db, record)


@router.post("/submissions/{entry_id}/versions", status_code=status.HTTP_201_CREATED)
def submit_version(
    entry_id: uuid.UUID, body: VersionIn, request: Request, auth: CurrentAuth, db: DbSession
) -> SubmissionOut:
    """Hands in a new version of an own template. Servers see it once it is approved."""
    record = _own_entry(db, auth, entry_id)
    versions = _versions(db, record.id)
    if any(v.status in REVIEW_OPEN for v in versions):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A version of this template is still waiting for review."
        )
    if any(v.version == body.version for v in versions):
        raise HTTPException(status.HTTP_409_CONFLICT, "This version was already submitted.")
    if record.egg_id is not None and not is_newer(body.version, record.version):
        raise HTTPException(422, f"The version must be newer than {record.version}.")
    egg_text = _check_egg(body.egg)
    db.add(
        MarketplaceVersion(
            entry_id=record.id,
            version=body.version,
            changelog=body.changelog,
            egg=egg_text,
            status="submitted",
            submitted_by=auth.user.id,
        )
    )
    # A template that was never approved goes back into the queue with this version.
    if record.egg_id is None:
        record.status = "submitted"
        record.version = body.version
        record.review_note = None
    db.commit()
    audit.record(
        db,
        "marketplace.submit_version",
        actor_id=auth.user.id,
        target_type="marketplace_package",
        target_id=str(record.id),
        ip=audit.client_ip(request),
        details={"name": record.name, "version": body.version},
    )
    return _submission_out(db, record)


@router.delete(
    "/submissions/{entry_id}/versions/{version_id}", status_code=status.HTTP_204_NO_CONTENT
)
def withdraw_version(
    entry_id: uuid.UUID, version_id: uuid.UUID, auth: CurrentAuth, db: DbSession
) -> None:
    """Takes back a version that nobody has looked at yet."""
    record = _own_entry(db, auth, entry_id)
    version = db.get(MarketplaceVersion, version_id)
    if version is None or version.entry_id != record.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found.")
    if version.status != "submitted":
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Only versions that are still waiting can be taken back."
        )
    db.delete(version)
    db.flush()
    if record.egg_id is None:
        left = _versions(db, record.id)
        if not left:
            # Nothing is left of a template that was never approved.
            db.delete(record)
        else:
            record.status = "rejected"
            record.version = left[0].version
    db.commit()


# --- Review by the team ---


def _review_item(db: Session, version: MarketplaceVersion, record: InstalledPackage) -> ReviewItem:
    preview: PreviewOut | None = None
    problem: str | None = None
    try:
        fields, _config, warnings = eggio.import_egg(json.loads(version.egg))
        meta = {"description": record.description or "", "version": version.version}
        preview = _preview_out(fields, warnings, meta)
    except (ValueError, KeyError, TypeError) as exc:
        problem = str(exc)
    submitter = db.get(User, version.submitted_by) if version.submitted_by else None
    reviewer = db.get(User, version.reviewed_by) if version.reviewed_by else None
    return ReviewItem(
        id=version.id,
        entry_id=record.id,
        name=record.name,
        category=record.category,
        description=record.description or "",
        icon=record.icon,
        trust=_trust(record),
        version=version.version,
        current_version=record.version if record.egg_id else None,
        changelog=version.changelog,
        status=version.status,
        submitted_by=submitter.email if submitter else "deleted account",
        submitted_at=version.submitted_at,
        reviewed_by=reviewer.email if reviewer else None,
        reviewed_at=version.reviewed_at,
        review_note=version.review_note,
        preview=preview,
        problem=problem,
    )


@router.get("/reviews")
def review_queue(
    _auth: AdminAuth,
    db: DbSession,
    state: Annotated[str, Query(pattern="^(open|done)$")] = "open",
) -> list[ReviewItem]:
    """Versions that wait for the team (open), or the latest decisions (done)."""
    query = (
        select(MarketplaceVersion, InstalledPackage)
        .join(InstalledPackage, InstalledPackage.id == MarketplaceVersion.entry_id)
        .where(InstalledPackage.source == PANEL)
    )
    if state == "open":
        query = query.where(MarketplaceVersion.status.in_(REVIEW_OPEN)).order_by(
            MarketplaceVersion.submitted_at
        )
    else:
        query = (
            query.where(MarketplaceVersion.status.in_(("approved", "rejected")))
            .order_by(MarketplaceVersion.reviewed_at.desc())
            .limit(50)
        )
    return [_review_item(db, v, r) for v, r in db.execute(query).all()]


def _open_version(
    db: Session, version_id: uuid.UUID
) -> tuple[MarketplaceVersion, InstalledPackage]:
    version = db.get(MarketplaceVersion, version_id)
    record = db.get(InstalledPackage, version.entry_id) if version else None
    if version is None or record is None or record.source != PANEL:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Submission not found.")
    if version.status not in REVIEW_OPEN:
        raise HTTPException(status.HTTP_409_CONFLICT, "This version was already decided.")
    return version, record


def _audit_review(
    db: Session,
    action: str,
    auth: AuthContext,
    request: Request,
    record: InstalledPackage,
    version: MarketplaceVersion,
) -> None:
    audit.record(
        db,
        action,
        actor_id=auth.user.id,
        target_type="marketplace_package",
        target_id=str(record.id),
        ip=audit.client_ip(request),
        details={"name": record.name, "version": version.version},
    )


@router.post("/reviews/{version_id}/start")
def start_review(
    version_id: uuid.UUID, request: Request, auth: AdminAuth, db: DbSession
) -> ReviewItem:
    """Marks a submission as being checked, so two people do not check it twice."""
    version, record = _open_version(db, version_id)
    version.status = "in_review"
    version.reviewed_by = auth.user.id
    if record.egg_id is None:
        record.status = "in_review"
    db.commit()
    _audit_review(db, "marketplace.review_start", auth, request, record, version)
    return _review_item(db, version, record)


def _free_egg_name(db: Session, nest_id: uuid.UUID, name: str) -> str:
    """The name, or the name with a number when the nest already has an egg called so."""
    taken = {n.lower() for n in db.scalars(select(Egg.name).where(Egg.nest_id == nest_id))}
    candidate, number = name, 2
    while candidate.lower() in taken:
        suffix = f" {number}"
        candidate = name[: 64 - len(suffix)] + suffix
        number += 1
    return candidate


@router.post("/reviews/{version_id}/approve")
def approve(
    version_id: uuid.UUID, body: ApproveIn, request: Request, auth: AdminAuth, db: DbSession
) -> ReviewItem:
    """Makes a version public. The first version creates the egg, later ones update it."""
    version, record = _open_version(db, version_id)
    if record.egg_id is not None and not is_newer(version.version, record.version):
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"The version must be newer than {record.version}."
        )
    fields, config, warnings = _import(json.loads(version.egg))
    egg = db.get(Egg, record.egg_id) if record.egg_id else None
    if egg is None:
        nest = _nest_for(db, body.nest_id)
        # The egg gets the name of the template, so it is easy to find under Nests & Eggs.
        egg_name = _free_egg_name(db, nest.id, record.name)
        create = _egg_create(nest.id, {**fields, "name": egg_name}, warnings)
        egg = _insert_egg(create, config, request, auth, db, "marketplace.install")
        record.egg_id = egg.id
        record.installed_by = auth.user.id
        record.installed_at = datetime.now(UTC)
    else:
        _rewrite_egg(db, egg, fields, config, warnings)
    now = datetime.now(UTC)
    version.status = "approved"
    version.reviewed_by = auth.user.id
    version.reviewed_at = now
    version.review_note = body.note or None
    record.status = "approved"
    record.version = version.version
    record.reviewed_by = auth.user.id
    record.reviewed_at = now
    record.review_note = body.note or None
    if body.trust is not None:
        record.trust = body.trust
    db.commit()
    _audit_review(db, "marketplace.approve", auth, request, record, version)
    return _review_item(db, version, record)


@router.post("/reviews/{version_id}/reject")
def reject(
    version_id: uuid.UUID, body: RejectIn, request: Request, auth: AdminAuth, db: DbSession
) -> ReviewItem:
    """Turns a version down. The reason is shown to the person who submitted it."""
    version, record = _open_version(db, version_id)
    now = datetime.now(UTC)
    version.status = "rejected"
    version.reviewed_by = auth.user.id
    version.reviewed_at = now
    version.review_note = body.note
    # A template that was never approved is rejected as a whole. An approved one stays
    # public with the version it has.
    if record.egg_id is None:
        record.status = "rejected"
        record.review_note = body.note
        record.reviewed_by = auth.user.id
        record.reviewed_at = now
    db.commit()
    _audit_review(db, "marketplace.reject", auth, request, record, version)
    return _review_item(db, version, record)


@router.patch("/entries/{entry_id}")
def update_entry(
    entry_id: uuid.UUID, body: EntryUpdate, request: Request, auth: AdminAuth, db: DbSession
) -> EntryOut:
    """Changes trust level, type, icon or description of a template from the panel."""
    record = db.get(InstalledPackage, entry_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found.")
    if _is_catalog(record):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Catalog packages are described by their catalog."
        )
    data = body.model_dump(exclude_unset=True)
    for key, value in data.items():
        # Only the icon can be cleared, the other fields always need a value.
        if value is not None or key == "icon":
            setattr(record, key, value)
    db.commit()
    audit.record(
        db,
        "marketplace.entry_update",
        actor_id=auth.user.id,
        target_type="marketplace_package",
        target_id=str(record.id),
        ip=audit.client_ip(request),
        details={"name": record.name, "fields": sorted(data)},
    )
    return EntryOut(
        id=record.id,
        name=record.name,
        category=record.category,
        description=record.description or "",
        icon=record.icon,
        status=_status(record),
        trust=_trust(record),
        version=record.version,
    )


# --- One-click deploy ---


class DeployIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    node_id: uuid.UUID
    owner_id: uuid.UUID | None = None
    # Without a port, the lowest free port of the node is taken.
    allocation_id: uuid.UUID | None = None
    memory_mb: int = 1024
    cpus: float = 1.0
    disk_mb: int = 5120
    variables: dict[str, str] = {}


@router.post("/installed/{record_id}/deploy", status_code=status.HTTP_201_CREATED)
def deploy(
    record_id: uuid.UUID, body: DeployIn, request: Request, auth: AdminAuth, db: DbSession
) -> ServerOut:
    """Creates a server from a template, with the defaults of the template.

    The server is created like one made by hand. The frontend starts the installation
    right after, the same way it does there.
    """
    record = db.get(InstalledPackage, record_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found.")
    if _status(record) != "approved" or record.egg_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This template is not ready to use yet.")
    if db.get(Node, body.node_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node not found.")
    allocation_id = body.allocation_id
    if allocation_id is None:
        allocation_id = db.scalar(
            select(Allocation.id)
            .where(Allocation.node_id == body.node_id, Allocation.server_id.is_(None))
            .order_by(Allocation.ip, Allocation.port)
            .limit(1)
        )
        if allocation_id is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This node has no free port. Add ports to the node first.",
            )
    try:
        create = ServerCreate(
            name=body.name,
            owner_id=body.owner_id or auth.user.id,
            node_id=body.node_id,
            egg_id=record.egg_id,
            allocation_id=allocation_id,
            memory_mb=body.memory_mb,
            cpus=body.cpus,
            disk_mb=body.disk_mb,
            variables=body.variables,
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        reason = first["msg"].removeprefix("Value error, ")
        raise HTTPException(422, f"{where}: {reason}") from None
    return create_server_record(db, create, request, auth, template=record)
