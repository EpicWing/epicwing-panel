"""Domain names for web hosting: normalising, validating and the DNS check.

The rules match the agent (agent/webpolicy.go validDomain), so the panel never sends
a domain the agent rejects. In 0.4.0 a domain is accepted when its DNS points to the
node and no other server has it. There is no TXT token, no wildcard and no DNS-01.
"""

import ipaddress
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass

import idna

MAX_DOMAIN_LENGTH = 253
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
# Names that can never get a public certificate.
_RESERVED_SUFFIXES = (
    "localhost",
    "local",
    "internal",
    "intranet",
    "lan",
    "home",
    "corp",
    "test",
    "example",
    "invalid",
    "onion",
    "alt",
    "arpa",
    "home.arpa",
)


class DomainError(ValueError):
    """The domain cannot be used. The message is meant for users."""


def normalize_domain(value: str) -> str:
    """Lower case, Punycode for international names, no dot at the end."""
    if not isinstance(value, str):
        raise DomainError("Enter a domain name.")
    value = value.strip()
    if not value:
        raise DomainError("Enter a domain name.")
    if value.endswith("."):
        raise DomainError("Leave out the dot at the end of the domain.")
    if value.startswith("*"):
        raise DomainError("Wildcard domains are not supported.")
    if any(c in value for c in "/:@ \t"):
        raise DomainError("Enter only the domain name, without http://, port or path.")
    try:
        ascii_name = idna.encode(value, uts46=True).decode("ascii")
    except idna.IDNAError as exc:
        raise DomainError("This is not a valid domain name.") from exc
    ascii_name = ascii_name.lower()
    _validate_ascii(ascii_name)
    return ascii_name


def _validate_ascii(name: str) -> None:
    if len(name) > MAX_DOMAIN_LENGTH:
        raise DomainError("The domain name is too long.")
    labels = name.split(".")
    if len(labels) < 2:
        raise DomainError("Use a full domain name such as www.example.com.")
    for label in labels:
        if not _LABEL_RE.match(label):
            raise DomainError("This is not a valid domain name.")
    if labels[-1].isdigit():
        raise DomainError("IP addresses cannot be used, enter a domain name.")
    try:
        ipaddress.ip_address(name)
    except ValueError:
        pass
    else:
        raise DomainError("IP addresses cannot be used, enter a domain name.")
    for suffix in _RESERVED_SUFFIXES:
        if name == suffix or name.endswith("." + suffix):
            raise DomainError("This domain cannot get a public certificate.")


def display_name(domain: str) -> str:
    """The Unicode form of a Punycode domain, for showing it to users."""
    try:
        return idna.decode(domain)
    except idna.IDNAError:
        return domain


def public_ipv4(value: str) -> str:
    try:
        address = ipaddress.IPv4Address(value.strip())
    except ValueError as exc:
        raise ValueError("Enter a valid IPv4 address.") from exc
    if not address.is_global:
        raise ValueError("The IPv4 address must be public.")
    return str(address)


def public_ipv6(value: str) -> str:
    try:
        address = ipaddress.IPv6Address(value.strip())
    except ValueError as exc:
        raise ValueError("Enter a valid IPv6 address.") from exc
    if not address.is_global:
        raise ValueError("The IPv6 address must be public.")
    return address.compressed


# DNS check

Resolver = Callable[[str, int], list[str]]


def system_resolver(domain: str, family: int) -> list[str]:
    """Addresses of one family through the system resolver. Empty when there are none."""
    try:
        infos = socket.getaddrinfo(domain, None, family, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        if exc.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", -5)):
            return []
        raise
    found: list[str] = []
    for info in infos:
        address = ipaddress.ip_address(info[4][0]).compressed
        if address not in found:
            found.append(address)
    return found


@dataclass(frozen=True)
class DnsResult:
    ok: bool
    # Short code for the frontend: ok, no_a, wrong_a, wrong_aaaa, aaaa_without_ipv6,
    # lookup_failed.
    code: str
    message: str
    a: tuple[str, ...] = ()
    aaaa: tuple[str, ...] = ()


def check_dns(
    domain: str, ipv4: str, ipv6: str | None, resolve: Resolver = system_resolver
) -> DnsResult:
    """Every A record must be the node's IPv4. AAAA records are allowed only when the
    node has a public IPv6, and then must all be that address. Let's Encrypt may
    validate over any of the addresses, so a single wrong one makes the check fail."""
    try:
        a = tuple(resolve(domain, socket.AF_INET))
        aaaa = tuple(resolve(domain, socket.AF_INET6))
    except (OSError, UnicodeError):
        return DnsResult(
            False, "lookup_failed", "The DNS lookup failed. Try again in a few minutes."
        )
    if not a:
        return DnsResult(False, "no_a", f"The domain has no A record. Point it to {ipv4}.", a, aaaa)
    wrong = [address for address in a if address != ipv4]
    if wrong:
        return DnsResult(
            False,
            "wrong_a",
            f"The A record points to {', '.join(wrong)}. It must point to {ipv4} only.",
            a,
            aaaa,
        )
    if aaaa:
        if not ipv6:
            return DnsResult(
                False,
                "aaaa_without_ipv6",
                "The domain has an AAAA record, but this node has no IPv6 address. "
                "Remove the AAAA record.",
                a,
                aaaa,
            )
        wrong6 = [address for address in aaaa if address != ipv6]
        if wrong6:
            return DnsResult(
                False,
                "wrong_aaaa",
                f"The AAAA record points to {', '.join(wrong6)}. "
                f"It must point to {ipv6} or be removed.",
                a,
                aaaa,
            )
    return DnsResult(True, "ok", "The domain points to this node.", a, aaaa)
