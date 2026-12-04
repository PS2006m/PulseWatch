import ipaddress

import pytest
from pulsewatch_common.netguard import DnsFailure, Guard, UnsafeURL, _pinned_request, fetch, ip_is_public

g = Guard(own_hosts={"pulsewatch.prathamshah.dev"})


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "127.255.255.254",
        "10.0.0.1",
        "172.16.5.5",
        "172.31.255.255",
        "192.168.1.1",
        "169.254.169.254",
        "169.254.0.1",
        "100.64.0.1",
        "100.127.255.255",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "192.0.0.5",
        "198.18.0.1",
        "::1",
        "::",
        "fc00::1",
        "fd12::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "::ffff:169.254.169.254",
        "64:ff9b::7f00:1",
        "64:ff9b::a9fe:a9fe",
        "2002:7f00:1::1",
        "2001::1",
        "2001:db8::1",
        "::127.0.0.1",
    ],
)
def test_blocked_ips(ip):
    assert not ip_is_public(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_ips(ip):
    assert ip_is_public(ipaddress.ip_address(ip))


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/",
        "file:///etc/passwd",
        "gopher://example.com",
        "javascript:alert(1)",
        "//example.com",
        "http://user:pass@example.com/",
        "http://user@example.com/",
        "https://example.com:8080/",
        "http://example.com:22/",
        "http://localhost/",
        "http://LOCALHOST./",
        "http://foo.local/",
        "http://x.internal/",
        "http://metadata.google.internal/",
        "http://intranet/",
        "http://pulsewatch.prathamshah.dev/",
        "http://PulseWatch.PrathamShah.dev./",
        "http://example.com/" + "a" * 2100,
        "",
        "http://",
        "http:///x",
        "http://exa mple.com/",
        "http://example.com/\r\nHost: evil",
        "http://[::1]:80@evil.com/",
    ],
)
def test_parse_rejects(url):
    with pytest.raises(UnsafeURL):
        g.parse(url)


@pytest.mark.parametrize(
    "url", ["https://example.com/", "http://example.com:80/x?y=1", "https://status.anthropic.com/api/v2/status.json"]
)
def test_parse_accepts(url):
    g.parse(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://2130706433/",
        "http://0x7f.0.0.1/",
        "http://017700000001/",
        "http://127.1/",
        "http://[::1]/",
        "http://[::ffff:7f00:1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/",
        "http://10.1.2.3/",
        "http://0.0.0.0/",
        "http://100.64.1.1/",
        "http://[fe80::1]/",
        "http://[fd00::1]/",
    ],
)
async def test_literal_and_numeric_hosts_refused(url):
    with pytest.raises((UnsafeURL, DnsFailure)):
        await g.validate(url)


async def test_any_private_answer_blocks(monkeypatch):
    """Rebinding style: one public and one private answer -> refused."""
    import asyncio
    import socket

    async def fake(self, host, port, **kw):
        return [(socket.AF_INET, 1, 6, "", ("93.184.216.34", port)), (socket.AF_INET, 1, 6, "", ("10.0.0.5", port))]

    monkeypatch.setattr(asyncio.get_event_loop().__class__, "getaddrinfo", fake)
    from pulsewatch_common import netguard

    monkeypatch.setattr(netguard, "_use_loop_resolver", True)
    with pytest.raises(UnsafeURL):
        await g.validate("http://rebind.example.com/")


async def test_dns_change_between_checks(monkeypatch):
    """Re-resolved on every check: a name that turns private later is refused."""
    import asyncio
    import socket

    answers = {"ip": "93.184.216.34"}

    async def fake(self, host, port, **kw):
        return [(socket.AF_INET, 1, 6, "", (answers["ip"], port))]

    monkeypatch.setattr(asyncio.get_event_loop().__class__, "getaddrinfo", fake)
    from pulsewatch_common import netguard

    monkeypatch.setattr(netguard, "_use_loop_resolver", True)
    t, ips = await g.validate("http://later.example.com/")
    assert ips == ["93.184.216.34"]
    answers["ip"] = "169.254.169.254"
    r = await fetch(g, "http://later.example.com/")
    assert r.error_kind == "blocked"


def test_pinned_request_keeps_host_and_sni():
    t = g.parse("https://Example.com/a/b?x=1")
    url, headers, ext = _pinned_request(t, "93.184.216.34")
    assert url == "https://93.184.216.34:443/a/b?x=1"
    assert headers["Host"] == "example.com"
    assert ext == {"sni_hostname": "example.com"}
    url6, _, _ = _pinned_request(t, "2606:4700::1111")
    assert url6.startswith("https://[2606:4700::1111]:443/")
