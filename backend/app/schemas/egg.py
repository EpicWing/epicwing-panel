import json
import re
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any, ClassVar, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.schemas.node import NAME_RE
from app.services import rules as rule_engine

IMAGE_RE = re.compile(r"[a-z0-9][a-z0-9._/:@-]{0,254}")
ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
MAX_SCRIPT_CHARS = 65_535
MAX_IMPORT_CHARS = 262_144


def clean_name(value: str) -> str:
    value = value.strip()
    if not NAME_RE.fullmatch(value):
        raise ValueError(
            "The name must be 1 to 64 characters and may only contain letters, "
            "digits, spaces, dots, underscores and hyphens."
        )
    return value


def clean_text(value: str, limit: int) -> str:
    value = value.strip()
    if len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError(f"At most {limit} characters, no control characters.")
    return value


def clean_image(value: str) -> str:
    value = value.strip()
    if not IMAGE_RE.fullmatch(value):
        raise ValueError("The image reference is invalid.")
    return value


def clean_env_name(value: str) -> str:
    value = value.strip()
    if not ENV_RE.fullmatch(value):
        raise ValueError("The variable name may only use letters, digits and underscores.")
    return value


def clean_script(value: str) -> str:
    if len(value) > MAX_SCRIPT_CHARS or "\x00" in value:
        raise ValueError("The script is too long or contains a NUL byte.")
    return value.replace("\r\n", "\n")


# The field name decides how a field is checked.
CLEANERS: dict[str, Callable[[str], str]] = {
    "name": clean_name,
    "description": lambda v: clean_text(v, 255),
    "docker_image": clean_image,
    "image": clean_image,
    "startup": lambda v: clean_text(v, 2048),
    "stop_command": lambda v: clean_text(v, 255),
    "install_script": clean_script,
    "env_variable": clean_env_name,
    "default_value": lambda v: clean_text(v, 1024),
    "rules": lambda v: clean_text(v, 512),
}


class CleanedFields(BaseModel):
    """Base class: checks and cleans text fields by their name."""

    cleaners: ClassVar[dict[str, Callable[[str], str]]] = CLEANERS

    @field_validator("*", check_fields=False)
    @classmethod
    def _clean_fields(cls, value: Any, info: ValidationInfo) -> Any:
        cleaner = cls.cleaners.get(info.field_name or "")
        if cleaner is None or value is None:
            return value
        return cleaner(value)


def reject_nulls(model: BaseModel, fields: tuple[str, ...]) -> None:
    """In partial updates a field that is sent must not be null."""
    for field in fields:
        if field in model.model_fields_set and getattr(model, field) is None:
            raise ValueError(f"{field} must not be null.")


class NestCreate(CleanedFields):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""


class NestUpdate(CleanedFields):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        reject_nulls(self, ("name", "description"))
        return self


class NestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    egg_count: int = 0
    created_at: datetime


class EggVariableIn(CleanedFields):
    model_config = ConfigDict(extra="forbid")

    name: str
    env_variable: str
    default_value: str = ""
    description: str = ""
    user_editable: bool = True
    user_viewable: bool = True
    secret: bool = False
    rules: str = "nullable|string"

    @model_validator(mode="after")
    def _check_rules(self) -> Self:
        found = rule_engine.problems(self.rules)
        if found:
            raise ValueError(f"Invalid rules for {self.env_variable}: {found[0]}")
        if self.default_value:
            problem = rule_engine.validate(self.default_value, self.rules)
            if problem:
                raise ValueError(
                    f"The default value of {self.env_variable} does not match its rules: {problem}"
                )
        return self


class EggVariableOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    env_variable: str
    default_value: str
    description: str
    user_editable: bool
    user_viewable: bool
    secret: bool = False
    rules: str


def _check_unique_env(variables: list[EggVariableIn] | None) -> None:
    if variables is None:
        return
    names = [v.env_variable for v in variables]
    if len(set(names)) != len(names):
        raise ValueError("A variable name is listed more than once.")


class EggCreate(CleanedFields):
    model_config = ConfigDict(extra="forbid")

    nest_id: uuid.UUID
    name: str
    description: str = ""
    docker_image: str
    startup: str = ""
    stop_command: str = ""
    install_script: str = ""
    # Key from the card background registry, "" for none. None lets bundled defaults apply.
    card_background: str | None = Field(default=None, max_length=64)
    variables: list[EggVariableIn] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def _check(self) -> Self:
        _check_unique_env(self.variables)
        return self


class EggUpdate(CleanedFields):
    """Partial update. If variables is sent, it replaces the whole list."""

    model_config = ConfigDict(extra="forbid")

    nest_id: uuid.UUID | None = None
    name: str | None = None
    description: str | None = None
    docker_image: str | None = None
    startup: str | None = None
    stop_command: str | None = None
    install_script: str | None = None
    card_background: str | None = Field(default=None, max_length=64)
    variables: list[EggVariableIn] | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _check(self) -> Self:
        reject_nulls(self, tuple(type(self).model_fields))
        _check_unique_env(self.variables)
        return self


class EggOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nest_id: uuid.UUID
    nest_name: str = ""
    name: str
    description: str
    docker_image: str
    startup: str
    stop_command: str
    install_script: str
    card_background: str | None = None
    variables: list[EggVariableOut] = []
    created_at: datetime

    @field_validator("card_background")
    @classmethod
    def _drop_removed_motif(cls, value: str | None) -> str | None:
        from app.services.card_backgrounds import known_or_none

        return known_or_none(value)


class EggImport(BaseModel):
    """An egg in Pterodactyl format (PTDL_v1 or PTDL_v2) and the nest for it."""

    model_config = ConfigDict(extra="forbid")

    nest_id: uuid.UUID
    egg: dict[str, Any]

    @field_validator("egg")
    @classmethod
    def _limit_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value, default=str)) > MAX_IMPORT_CHARS:
            raise ValueError("The egg file is too large.")
        return value


class EggImported(EggOut):
    warnings: list[str] = []
