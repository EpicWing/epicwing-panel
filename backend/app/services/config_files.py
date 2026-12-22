"""Config files of an egg ("config.files" in the Pterodactyl format).

Before every start the values from the egg are written into files of the server,
for example the port of the allocation into server.properties. Pterodactyl Wings
does the same, so imported eggs expect it.

Supported parsers: properties, ini, file, json and yaml/yml. xml is skipped with a
log line. The panel reads and writes the files through the agent's normal file
commands, so this works with every agent version.
"""

import asyncio
import base64
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import yaml

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 32
PARSERS = {"properties", "ini", "file", "json", "yaml", "yml"}
# These can start from an empty file when the server has not written one yet.
CREATABLE = {"properties", "ini", "json", "yaml", "yml"}

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")


@dataclass
class ConfigFile:
    path: str
    parser: str
    find: dict[str, str]


@dataclass
class Context:
    ip: str | None
    port: int | None
    memory_mb: int | None
    variables: dict[str, str]


def parse_spec(config_text: str | None) -> list[ConfigFile]:
    """The "files" part of the stored egg config. Invalid parts are left out."""
    try:
        config = json.loads(config_text or "{}")
    except ValueError:
        return []
    files = config.get("files") if isinstance(config, dict) else None
    if isinstance(files, str):
        try:
            files = json.loads(files)
        except ValueError:
            return []
    if not isinstance(files, dict):
        return []
    result = []
    for path, entry in list(files.items())[:MAX_FILES]:
        if not isinstance(path, str) or not path.strip() or not isinstance(entry, dict):
            continue
        parser = str(entry.get("parser") or "").lower()
        find = entry.get("find")
        if not isinstance(find, dict):
            continue
        # Only plain text values. Wings also allows {"match": ..., "replace": ...}.
        values = {str(k): v for k, v in find.items() if isinstance(v, str | int | float | bool)}
        values = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in values.items()}
        if values:
            result.append(ConfigFile(path=path.strip().lstrip("/"), parser=parser, find=values))
    return result


def render(value: str, ctx: Context) -> str | None:
    """Fills in the placeholders. None when one of them is unknown, so the key is skipped
    instead of writing a literal {{...}} into the file."""
    unknown = False

    def replace(match: re.Match[str]) -> str:
        nonlocal unknown
        key = match.group(1)
        if key == "server.build.default.port":
            return str(ctx.port) if ctx.port is not None else ""
        if key == "server.build.default.ip":
            # Inside the container, so all interfaces is right without an allocation.
            return ctx.ip or "0.0.0.0"  # noqa: S104
        if key == "server.build.memory":
            return str(ctx.memory_mb or 0)
        for prefix in ("server.build.env.", "env."):
            if key.startswith(prefix):
                return ctx.variables.get(key[len(prefix) :], "")
        unknown = True
        return match.group(0)

    out = _PLACEHOLDER.sub(replace, value)
    return None if unknown else out


def _set_lines(
    lines: list[str],
    changes: dict[str, str],
    match: Callable[[str], str | None],
    line: Callable[[str, str], str],
) -> list[str]:
    left = dict(changes)
    out = []
    for raw in lines:
        key = match(raw)
        if key is not None and key in left:
            out.append(line(key, left.pop(key)))
        else:
            out.append(raw)
    out.extend(line(k, v) for k, v in left.items())
    return out


def apply_properties(text: str, changes: dict[str, str]) -> str:
    def match(raw: str) -> str | None:
        stripped = raw.strip()
        if not stripped or stripped[0] in "#!":
            return None
        key = re.split(r"\s*[=:]", stripped, maxsplit=1)[0]
        return key.strip()

    lines = text.splitlines()
    return "\n".join(_set_lines(lines, changes, match, lambda k, v: f"{k}={v}")) + "\n"


def _ini_key(key: str) -> tuple[str, str]:
    """ "[Section.Name].key" or "section.key" into section and key. No section: ("", key)."""
    if key.startswith("["):
        end = key.find("]")
        if end > 0:
            return key[1:end], key[end + 1 :].lstrip(".")
    section, _, name = key.partition(".")
    return (section, name) if name else ("", section)


def apply_ini(text: str, changes: dict[str, str]) -> str:
    pending: dict[str, dict[str, str]] = {}
    for key, value in changes.items():
        section, name = _ini_key(key)
        pending.setdefault(section, {})[name] = value
    out: list[str] = []
    section = ""

    def flush(current: str) -> None:
        # New keys go to the end of their section, before its trailing blank lines.
        values = pending.pop(current, {})
        if not values:
            return
        at = len(out)
        while at > 0 and not out[at - 1].strip():
            at -= 1
        out[at:at] = [f"{name}={value}" for name, value in values.items()]

    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            flush(section)
            section = stripped[1:-1]
            out.append(raw)
            continue
        if stripped and stripped[0] not in "#;" and "=" in stripped:
            name = stripped.split("=", 1)[0].strip()
            todo = pending.get(section, {})
            if name in todo:
                out.append(f"{name}={todo.pop(name)}")
                continue
        out.append(raw)
    flush(section)
    for missing, values in pending.items():
        if missing:
            out.append(f"[{missing}]")
        out.extend(f"{name}={value}" for name, value in values.items())
    return "\n".join(out) + "\n"


def apply_file(text: str, changes: dict[str, str]) -> str:
    """Every line that starts with a key is replaced by its value. Keys that match no
    line are not added, the same as in Wings."""
    out = []
    for raw in text.splitlines():
        for key, value in changes.items():
            if raw.startswith(key):
                out.append(value)
                break
        else:
            out.append(raw)
    return "\n".join(out) + "\n"


_INDEX = re.compile(r"^(.*)\[(\d+)\]$")


def _typed(old: Any, value: str) -> Any:
    """Numbers and booleans stay numbers and booleans, so a game does not get "20"."""
    flag = value.lower()
    if isinstance(old, bool):
        return flag == "true" if flag in ("true", "false") else value
    if isinstance(old, int | float):
        try:
            return int(value) if isinstance(old, int) else float(value)
        except ValueError:
            return value
    if old is None:
        if flag in ("true", "false"):
            return flag == "true"
        if re.fullmatch(r"-?\d+", value):
            return int(value)
    return value


def _set_path(data: Any, path: str, value: str) -> Any:
    parts = path.split(".")
    if not isinstance(data, dict):
        data = {}
    node: Any = data
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        index = None
        found = _INDEX.match(part)
        if found:
            part, index = found.group(1), int(found.group(2))
        if index is None:
            if last:
                node[part] = _typed(node.get(part), value)
                return data
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
            continue
        items = node.get(part)
        if not isinstance(items, list):
            items = []
            node[part] = items
        while len(items) <= index:
            items.append({} if not last else None)
        if last:
            items[index] = _typed(items[index], value)
            return data
        if not isinstance(items[index], dict):
            items[index] = {}
        node = items[index]
    return data


def apply_json(text: str, changes: dict[str, str]) -> str:
    data = json.loads(text) if text.strip() else {}
    for key, value in changes.items():
        data = _set_path(data, key, value)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def apply_yaml(text: str, changes: dict[str, str]) -> str:
    # Comments in the file are lost, as with most YAML tools. Wings behaves the same.
    data = yaml.safe_load(text) if text.strip() else {}
    for key, value in changes.items():
        data = _set_path(data, key, value)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


APPLY: dict[str, Callable[[str, dict[str, str]], str]] = {
    "properties": apply_properties,
    "ini": apply_ini,
    "file": apply_file,
    "json": apply_json,
    "yaml": apply_yaml,
    "yml": apply_yaml,
}


Send = Callable[[str, dict[str, Any]], Awaitable[tuple[bool, dict[str, Any], str]]]


async def _read(send: Send, path: str) -> str | None:
    """The whole file, or None when it does not exist. Raises when it is too large."""
    chunks: list[bytes] = []
    offset = 0
    while True:
        ok, data, error = await send(
            "file.read", {"path": path, "offset": offset, "length": MAX_FILE_BYTES}
        )
        if not ok:
            if "no such file" in error.lower():
                return None
            raise ValueError(error or "read failed")
        chunk = base64.b64decode(data.get("data") or "")
        chunks.append(chunk)
        offset += len(chunk)
        if offset > MAX_FILE_BYTES:
            raise ValueError("file is too large")
        if data.get("eof") or not chunk:
            break
    return b"".join(chunks).decode("utf-8", errors="replace")


async def apply_all(send: Send, files: list[ConfigFile], ctx: Context) -> list[str]:
    """Writes all files. Returns one line per file for the log. A broken file never
    stops the start: the server starts with the file as it was."""
    notes = []
    for entry in files:
        if entry.parser not in PARSERS:
            notes.append(
                f"{entry.path}: parser {entry.parser or '(none)'} is not supported, skipped"
            )
            continue
        changes = {}
        for key, raw in entry.find.items():
            value = render(raw, ctx)
            if value is not None:
                changes[key] = value
        if not changes:
            continue
        try:
            text = await _read(send, entry.path)
            if text is None:
                if entry.parser not in CREATABLE:
                    continue
                text = ""
            # In a thread: a large YAML file takes seconds and must not stop the panel.
            new = await asyncio.to_thread(APPLY[entry.parser], text, changes)
            if new == text:
                continue
            payload = base64.b64encode(new.encode("utf-8")).decode("ascii")
            ok, _, error = await send(
                "file.write",
                {
                    "path": entry.path,
                    "offset": 0,
                    "data": payload,
                    "create": True,
                    "truncate": True,
                },
            )
            if not ok:
                raise ValueError(error or "write failed")
            notes.append(f"{entry.path}: updated")
        except (ValueError, yaml.YAMLError, json.JSONDecodeError) as exc:
            notes.append(f"{entry.path}: not changed ({exc})")
    return notes
