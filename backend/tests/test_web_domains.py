import socket

import pytest

from app.schemas.web import DomainCreate, NodeWebUpdate
from app.services.web import agent_supports_web
from app.services.web_domains import DomainError, check_dns, display_name, normalize_domain

IPV4 = "203.0.113.10"
IPV6 = "2001:db8::10"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("example.com", "example.com"),
        ("  WWW.Example.COM ", "www.example.com"),
        ("münchen.de", "xn--mnchen-3ya.de"),
        ("Bücher.Example.org", "xn--bcher-kva.example.org"),
        ("xn--mnchen-3ya.de", "xn--mnchen-3ya.de"),
        ("a-b.c-d.io", "a-b.c-d.io"),
    ],
)
def test_domains_are_normalised(raw, expected):
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "example.com.",
        "*.example.com",
        "localhost",
        "intern",
        "https://example.com",
        "example.com/path",
        "example.com:8080",
        "user@example.com",
        "exa mple.com",
        "exa_mple.com",
        "-a.example.com",
        "a-.example.com",
        "a..example.com",
        "1.2.3.4",
        "example.123",
        "server.local",
        "printer.lan",
        "app.test",
        "x.localhost",
        "a" * 64 + ".com",
        ("a" * 60 + ".") * 5 + "com",
    ],
)
def test_bad_domains_are_rejected(raw):
    with pytest.raises(DomainError):
        normalize_domain(raw)


def test_display_name_shows_unicode():
    assert display_name("xn--mnchen-3ya.de") == "münchen.de"
    assert display_name("example.com") == "example.com"


def test_create_schema_normalises_and_checks_the_port():
    assert DomainCreate(domain="Shop.Example.com").domain == "shop.example.com"
    with pytest.raises(ValueError):
        DomainCreate(domain="shop.example.com", target_port=0)
    with pytest.raises(ValueError):
        DomainCreate(domain="shop.example.com", target_port=65536)
    with pytest.raises(ValueError):
        DomainCreate(domain="shop.example.com", extra=1)


def test_node_web_settings_need_public_addresses():
    ok = NodeWebUpdate(web_enabled=True, web_ipv4=" 1.2.3.4 ", web_ipv6="2A01:4F8:0::10")
    assert (ok.web_ipv4, ok.web_ipv6) == ("1.2.3.4", "2a01:4f8::10")
    with pytest.raises(ValueError):
        NodeWebUpdate(web_enabled=True)
    # Private, loopback, shared and documentation ranges are not reachable for ACME.
    for bad in ("10.0.0.1", "192.168.1.1", "127.0.0.1", "100.64.0.1", "203.0.113.10", "1.2.3"):
        with pytest.raises(ValueError):
            NodeWebUpdate(web_enabled=True, web_ipv4=bad)
    with pytest.raises(ValueError):
        NodeWebUpdate(web_enabled=True, web_ipv4="1.2.3.4", web_ipv6="fd00::1")
    with pytest.raises(ValueError):
        NodeWebUpdate(web_enabled=True, web_ipv4="1.2.3.4", acme_email="not an email")
    with pytest.raises(ValueError):
        NodeWebUpdate(web_enabled=True, web_ipv4="1.2.3.4", acme_ca="https://x")
    assert NodeWebUpdate(web_enabled=False).web_ipv4 is None


def _resolver(a=(), aaaa=(), fail=False):
    def resolve(domain, family):
        if fail:
            raise OSError("no resolver")
        return list(a) if family == socket.AF_INET else list(aaaa)

    return resolve


def test_dns_check():
    def check(ipv6=None, **records):
        return check_dns("shop.example.com", IPV4, ipv6, _resolver(**records))

    assert check(a=[IPV4]).ok
    assert check(ipv6=IPV6, a=[IPV4], aaaa=[IPV6]).ok
    assert check(ipv6=IPV6, a=[IPV4]).ok
    assert check(a=[]).code == "no_a"
    assert check(a=["198.51.100.1"]).code == "wrong_a"
    # One wrong address is enough to fail: Let's Encrypt may pick it.
    assert check(a=[IPV4, "198.51.100.1"]).code == "wrong_a"
    assert check(a=[IPV4], aaaa=[IPV6]).code == "aaaa_without_ipv6"
    assert check(ipv6=IPV6, a=[IPV4], aaaa=["2001:db8::99"]).code == "wrong_aaaa"
    assert check(fail=True).code == "lookup_failed"
    assert IPV4 in check(a=[]).message


@pytest.mark.parametrize(
    ("version", "ok"),
    [
        (None, False),
        ("", False),
        ("0.3.6-beta", False),
        ("v0.3.9", False),
        ("0.4.0", True),
        ("0.4.0-beta", True),
        ("1.0.0", True),
        ("dev", True),
    ],
)
def test_agent_version_gate(version, ok):
    assert agent_supports_web(version) is ok
