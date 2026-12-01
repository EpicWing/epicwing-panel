import re
import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.web_domains import DomainError, normalize_domain, public_ipv4, public_ipv6

EMAIL_RE = re.compile(r"^[^@\s\"'<>\\]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")

DomainStatus = Literal["pending_dns", "pending_cert", "active", "error", "disabled"]


class DomainCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain: str = Field(min_length=1, max_length=300)
    # Port inside the web server. Empty: the port of the egg's web section, else the
    # primary port of the server.
    target_port: int | None = Field(default=None, ge=1, le=65535)
    redirect_http: bool = True
    redirect_to: uuid.UUID | None = None

    @field_validator("domain")
    @classmethod
    def _domain(cls, value: str) -> str:
        try:
            return normalize_domain(value)
        except DomainError as exc:
            raise ValueError(str(exc)) from exc


class DomainOut(BaseModel):
    id: uuid.UUID
    domain: str
    # Unicode form of an international domain, the same as domain otherwise.
    display_name: str
    target_port: int
    redirect_http: bool
    redirect_to: uuid.UUID | None
    status: DomainStatus
    # Short, safe explanation of the status.
    reason: str | None
    verified_at: datetime | None
    cert_not_after: datetime | None
    last_checked_at: datetime | None
    created_at: datetime
    # Raw error of the proxy, only for administrators.
    technical: str | None = None
    # Only when adding: the server became a web server and its container still has
    # the old network setup. The next start (or restart) applies it.
    restart_required: bool = False


class DomainList(BaseModel):
    limit: int
    # IPv4 and IPv6 the DNS records must point to, None while web hosting is off.
    ipv4: str | None
    ipv6: str | None
    web_available: bool
    items: list[DomainOut]


class DnsCheckOut(BaseModel):
    ok: bool
    code: str
    message: str
    a: list[str]
    aaaa: list[str]
    domain: DomainOut


class NodeWebUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    web_enabled: bool
    web_ipv4: str | None = None
    web_ipv6: str | None = None
    acme_email: str | None = Field(default=None, max_length=254)
    acme_ca: Literal["staging", "production"] = "production"

    @field_validator("web_ipv4")
    @classmethod
    def _ipv4(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return public_ipv4(value)

    @field_validator("web_ipv6")
    @classmethod
    def _ipv6(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return public_ipv6(value)

    @field_validator("acme_email")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not EMAIL_RE.match(value):
            raise ValueError("Enter a valid email address.")
        return value

    @model_validator(mode="after")
    def _needs_address(self) -> Self:
        if self.web_enabled and not self.web_ipv4:
            raise ValueError("Web hosting needs the public IPv4 address of the node.")
        return self


class NodeWebOut(BaseModel):
    node_id: uuid.UUID
    web_enabled: bool
    web_ipv4: str | None
    web_ipv6: str | None
    acme_email: str | None
    acme_ca: str
    proxy_status: str | None
    proxy_message: str | None
    proxy_version: str | None
    proxy_last_sync_at: datetime | None
    proxy_last_error: str | None
    agent_supports_web: bool
    domains: int
