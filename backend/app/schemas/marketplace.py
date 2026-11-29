"""Package format of the marketplace (manifest.json) and the catalog (index.json)."""

import re
import uuid
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.egg import clean_name, clean_text

SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,62}")
REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9._-]{1,100}")
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
VERSION_RE = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}(?:-[0-9A-Za-z.-]{1,32})?")
PATH_RE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")

Category = Literal["game", "plugin", "mod", "modpack", "bot", "app", "database", "voice", "tool"]
# Older names, still accepted so existing packages keep working.
LEGACY_CATEGORIES = {"egg": "game", "bot-template": "bot", "docker-template": "app"}
# These categories deliver an egg. The others add files to a server and cannot be installed yet.
INSTALLABLE: frozenset[str] = frozenset({"game", "bot", "app", "database", "voice", "tool"})
# Content for an existing server. It must name the game it is for.
CONTENT: frozenset[str] = frozenset({"plugin", "mod", "modpack"})
# Content the panel can put into a server today: one file into one folder.
SERVER_INSTALLABLE: frozenset[str] = frozenset({"plugin", "mod"})
FILE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}")
GAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
LOADER_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,23}")
GAME_VERSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,23}")


def version_tuple(value: str) -> tuple[int, int, int, int, str]:
    """Sort key for 1.2.3 versions. A pre-release (1.2.3-beta) comes before 1.2.3."""
    core, _, pre = value.partition("-")
    parts = core.split(".")
    try:
        major, minor, patch = (int(p) for p in (parts + ["0", "0", "0"])[:3])
    except ValueError:
        return (0, 0, 0, 0, value)
    return (major, minor, patch, 0 if pre else 1, pre)


def is_newer(candidate: str | None, current: str | None) -> bool:
    if not candidate or not current:
        return False
    return version_tuple(candidate) > version_tuple(current)


def legacy_category(value: object) -> object:
    return LEGACY_CATEGORIES.get(value, value) if isinstance(value, str) else value


def clean_list(values: list[str], pattern: re.Pattern[str], lower: bool = True) -> list[str]:
    out: list[str] = []
    for raw in values:
        item = raw.strip().lower() if lower else raw.strip()
        if pattern.fullmatch(item) and item not in out:
            out.append(item)
    return out


def valid_repo(value: str) -> bool:
    return bool(REPO_RE.fullmatch(value)) and not any(p in {".", ".."} for p in value.split("/"))


def valid_path(value: str) -> bool:
    return bool(PATH_RE.fullmatch(value)) and not any(p in {".", ".."} for p in value.split("/"))


class FileRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    sha256: str

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        if not valid_path(value):
            raise ValueError("The file path is invalid.")
        return value

    @field_validator("sha256")
    @classmethod
    def _sha(cls, value: str) -> str:
        value = value.lower()
        if not SHA256_RE.fullmatch(value):
            raise ValueError("The SHA-256 checksum is invalid.")
        return value


class ContentFile(FileRef):
    """A file that is copied into a server, for example a plugin jar."""

    name: str
    # Folder inside the server. Empty: plugins/ for plugins, mods/ for mods.
    target: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not FILE_NAME_RE.fullmatch(value) or value.endswith(".part"):
            raise ValueError("The file name may only use letters, digits, dots, plus and hyphens.")
        return value

    @field_validator("target")
    @classmethod
    def _target(cls, value: str) -> str:
        value = value.strip("/")
        if value and not valid_path(value):
            raise ValueError("The target folder is invalid.")
        return value


class Manifest(BaseModel):
    # Unknown fields are ignored, so newer packages still load in an older panel.
    model_config = ConfigDict(extra="ignore")

    schema_version: Literal[1]
    id: str
    name: str
    description: str = ""
    version: str
    author: str
    category: Category
    repository: str
    license: str
    # Which view a server of this package gets (planned, ignored by the panel for now).
    ui_profile: str | None = Field(default=None, max_length=32)
    game: str | None = None
    loaders: list[str] = Field(default_factory=list, max_length=16)
    game_versions: list[str] = Field(default_factory=list, max_length=200)
    egg: FileRef | None = None
    file: ContentFile | None = None

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not SLUG_RE.fullmatch(value):
            raise ValueError("The id may only use a-z, 0-9 and hyphens (2 to 63 characters).")
        return value

    @field_validator("name", "author", "license")
    @classmethod
    def _short(cls, value: str) -> str:
        value = clean_text(value, 64)
        if not value:
            raise ValueError("This field must not be empty.")
        return value

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return clean_text(value, 255)

    @field_validator("version")
    @classmethod
    def _version(cls, value: str) -> str:
        if not VERSION_RE.fullmatch(value):
            raise ValueError("The version must look like 1.2.3.")
        return value

    @field_validator("repository")
    @classmethod
    def _repository(cls, value: str) -> str:
        if not valid_repo(value):
            raise ValueError("The repository must be owner/name.")
        return value

    @field_validator("category", mode="before")
    @classmethod
    def _category(cls, value: object) -> object:
        return legacy_category(value)

    @field_validator("game")
    @classmethod
    def _game(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().lower()
        if not GAME_RE.fullmatch(value):
            raise ValueError("The game must use a-z, 0-9 and hyphens, like minecraft.")
        return value

    @field_validator("loaders")
    @classmethod
    def _loaders(cls, value: list[str]) -> list[str]:
        return clean_list(value, LOADER_RE)

    @field_validator("game_versions")
    @classmethod
    def _game_versions(cls, value: list[str]) -> list[str]:
        return clean_list(value, GAME_VERSION_RE, lower=False)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.category in INSTALLABLE and self.egg is None:
            raise ValueError("This category needs an egg file.")
        if self.category in CONTENT and self.game is None:
            raise ValueError("Plugins, mods and modpacks must name their game.")
        if self.category in SERVER_INSTALLABLE and self.file is None:
            raise ValueError("Plugins and mods need a file.")
        return self


MAX_INDEX_PACKAGES = 20000
TAG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,23}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class IndexEntry(BaseModel):
    """One line of the catalog. It holds everything the list needs."""

    model_config = ConfigDict(extra="ignore")

    id: str
    repo: str
    commit: str
    path: str = "manifest.json"
    manifest_sha256: str
    name: str
    description: str = ""
    version: str
    author: str
    license: str
    category: Category
    tags: list[str] = Field(default_factory=list, max_length=8)
    game: str | None = None
    loaders: list[str] = Field(default_factory=list, max_length=16)
    game_versions: list[str] = Field(default_factory=list, max_length=200)
    downloads: int | None = Field(default=None, ge=0, le=10**12)
    updated_at: str | None = None

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not SLUG_RE.fullmatch(value):
            raise ValueError("The package id is invalid.")
        return value

    @field_validator("repo")
    @classmethod
    def _repo(cls, value: str) -> str:
        if not valid_repo(value):
            raise ValueError("The repository must be owner/name.")
        return value

    @field_validator("commit")
    @classmethod
    def _commit(cls, value: str) -> str:
        value = value.lower()
        if not COMMIT_RE.fullmatch(value):
            raise ValueError("Packages must be pinned to a full 40 character commit.")
        return value

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        if not valid_path(value):
            raise ValueError("The manifest path is invalid.")
        return value

    @field_validator("manifest_sha256")
    @classmethod
    def _sha(cls, value: str) -> str:
        value = value.lower()
        if not SHA256_RE.fullmatch(value):
            raise ValueError("The SHA-256 checksum is invalid.")
        return value

    @field_validator("name", "author", "license")
    @classmethod
    def _short(cls, value: str) -> str:
        value = clean_text(value, 64)
        if not value:
            raise ValueError("This field must not be empty.")
        return value

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return clean_text(value, 255)

    @field_validator("version")
    @classmethod
    def _version(cls, value: str) -> str:
        if not VERSION_RE.fullmatch(value):
            raise ValueError("The version must look like 1.2.3.")
        return value

    @field_validator("updated_at")
    @classmethod
    def _updated(cls, value: str | None) -> str | None:
        if value is not None and not DATE_RE.fullmatch(value):
            raise ValueError("The date must look like 2026-01-31.")
        return value

    @field_validator("category", mode="before")
    @classmethod
    def _category(cls, value: object) -> object:
        return legacy_category(value)

    @field_validator("game", mode="before")
    @classmethod
    def _game(cls, value: object) -> str | None:
        text = value.strip().lower() if isinstance(value, str) else ""
        return text if GAME_RE.fullmatch(text) else None

    @field_validator("loaders")
    @classmethod
    def _loaders(cls, value: list[str]) -> list[str]:
        return clean_list(value, LOADER_RE)

    @field_validator("game_versions")
    @classmethod
    def _game_versions(cls, value: list[str]) -> list[str]:
        return clean_list(value, GAME_VERSION_RE, lower=False)

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        return [t for t in (v.strip().lower() for v in value) if TAG_RE.fullmatch(t)]


class Index(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: Literal[2]
    # Entries are validated one by one by the service, so one bad entry does not hide the rest.
    packages: list[dict] = Field(max_length=MAX_INDEX_PACKAGES)


# --- Submissions in the panel ---

# What can be submitted: server templates only, no plugins or mods.
SubmitCategory = Literal["game", "bot", "app", "database", "tool"]
# Icons the panel draws itself. No uploaded images, so nothing foreign is rendered.
Icon = Literal["game", "bot", "web", "database", "tool", "voice", "terminal", "chart", "box"]
Trust = Literal["verified", "community"]
REVIEW_OPEN: frozenset[str] = frozenset({"submitted", "in_review"})
MAX_EGG_BYTES = 512 * 1024


class VersionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    changelog: str = ""
    # The egg in Pterodactyl format (the file the egg export creates).
    egg: dict

    @field_validator("version")
    @classmethod
    def _version(cls, value: str) -> str:
        value = value.strip().removeprefix("v")
        if not VERSION_RE.fullmatch(value):
            raise ValueError("The version must look like 1.2.3.")
        return value

    @field_validator("changelog")
    @classmethod
    def _changelog(cls, value: str) -> str:
        value = value.strip()
        if len(value) > 1000 or "\x00" in value:
            raise ValueError("At most 1000 characters.")
        return value


class SubmissionIn(VersionIn):
    name: str
    category: SubmitCategory
    description: str = ""
    icon: Icon | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        # The egg gets this name on approval, so the same rules apply.
        value = clean_name(value)
        if len(value) < 2:
            raise ValueError("The name needs at least 2 characters.")
        return value

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return clean_text(value, 255)


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = ""

    @field_validator("note")
    @classmethod
    def _note(cls, value: str) -> str:
        value = value.strip()
        if len(value) > 500 or "\x00" in value:
            raise ValueError("At most 500 characters.")
        return value


class ApproveIn(ReviewDecision):
    trust: Trust | None = None
    nest_id: uuid.UUID | None = None


class RejectIn(ReviewDecision):
    @field_validator("note")
    @classmethod
    def _reason(cls, value: str) -> str:
        if len(value.strip()) < 3:
            raise ValueError("Please give a short reason.")
        return value


class EntryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trust: Trust | None = None
    category: SubmitCategory | None = None
    icon: Icon | None = None
    description: str | None = None

    @field_validator("description")
    @classmethod
    def _description(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value, 255)
