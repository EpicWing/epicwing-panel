"""Background images for server cards.

The motifs live in backend/card_backgrounds: one image file and one entry in
manifest.json each. A new motif needs no code change. Which background a card shows
is decided here, in resolve(); the frontend only gets the finished URL.
"""

import hashlib
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Egg

log = logging.getLogger(__name__)

DIRECTORY = Path(__file__).resolve().parents[2] / "card_backgrounds"
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MODES = ("auto", "preset", "upload", "default")

# Size of the stored upload. Two times the size of a grid card, so it is sharp on
# high-density screens; the list layout crops it with object-fit.
WIDTH = 960
HEIGHT = 480
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MEDIA_TYPES = {
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    path: Path
    media_type: str
    version: str
    # Exact egg names this motif is pre-assigned to (data, applied by apply_egg_defaults).
    eggs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Registry:
    default: str
    presets: dict[str, Preset] = field(default_factory=dict)


def _load(directory: Path) -> Registry:
    raw = json.loads((directory / "manifest.json").read_text())
    presets: dict[str, Preset] = {}
    for entry in raw.get("presets", []):
        key = str(entry.get("key", ""))
        path = directory / str(entry.get("file", ""))
        media_type = MEDIA_TYPES.get(path.suffix.lower())
        # A broken entry is skipped with a log line instead of breaking the whole list.
        if not KEY_RE.fullmatch(key) or key in presets:
            log.warning("card background %r: invalid or duplicate key, skipped", key)
            continue
        if media_type is None or path.parent != directory or not path.is_file():
            log.warning("card background %r: file %s missing or not an image", key, path.name)
            continue
        version = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        eggs = tuple(str(name) for name in entry.get("eggs", []) if isinstance(name, str))
        presets[key] = Preset(key, str(entry.get("label") or key), path, media_type, version, eggs)
    default = str(raw.get("default", ""))
    if default not in presets:
        raise RuntimeError(f"The default card background {default!r} is missing.")
    return Registry(default=default, presets=presets)


@lru_cache(maxsize=1)
def registry() -> Registry:
    return _load(DIRECTORY)


def preset_url(key: str) -> str:
    preset = registry().presets[key]
    return f"/api/card-backgrounds/{preset.key}?v={preset.version}"


def upload_url(server_id: uuid.UUID, sha256: str) -> str:
    return f"/api/servers/{server_id}/card-background?v={sha256[:16]}"


@dataclass(frozen=True)
class Resolved:
    # upload, preset, egg or default: where the picture came from.
    source: str
    url: str


def resolve(
    server_id: uuid.UUID,
    mode: str | None,
    key: str | None,
    image_sha: str | None,
    egg_background: str | None,
) -> Resolved:
    """The one place that decides which background a server card shows.

    Anything that no longer exists (a deleted upload, a removed preset) falls back to the
    neutral default, so a card always has a valid picture.
    """
    reg = registry()
    if mode == "upload" and image_sha:
        return Resolved("upload", upload_url(server_id, image_sha))
    if mode == "preset" and key in reg.presets:
        return Resolved("preset", preset_url(key))
    if mode in (None, "auto") and egg_background in reg.presets:
        return Resolved("egg", preset_url(egg_background))
    return Resolved("default", preset_url(reg.default))


def is_known(key: str) -> bool:
    return key in registry().presets


def known_or_none(key: str | None) -> str | None:
    """key if the motif still exists. A removed motif reads as "not chosen", so forms
    that send the value back are not rejected. An empty string ("no motif") stays."""
    if key is None or key == "" or is_known(key):
        return key
    return None


def default_for_egg(name: str) -> str | None:
    """The bundled motif for an egg name, from the manifest. Exact match, ignoring case."""
    wanted = name.strip().casefold()
    for preset in registry().presets.values():
        if any(wanted == egg.casefold() for egg in preset.eggs):
            return preset.key
    return None


def apply_egg_defaults(db: Session) -> int:
    """Fills in the bundled motif for eggs that have none decided yet (NULL).

    An empty string is a deliberate "no motif" and stays untouched. Returns the count.
    """
    changed = 0
    for egg in db.scalars(select(Egg).where(Egg.card_background.is_(None))):
        key = default_for_egg(egg.name)
        if key is not None:
            egg.card_background = key
            changed += 1
    if changed:
        db.commit()
    return changed
