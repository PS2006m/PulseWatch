"""Safe fetching of user-supplied URLs (spec section 6). The most security-critical module.

Rules: http/https only, ports 80/443, no credentials, every resolved address must be public,
the connection is pinned to the validated IP (defeats DNS rebinding), every redirect hop is
re-validated, and bodies are never kept (read at most 1 MB, then dropped).
"""

from __future__ import annotations

import asyncio
import contextvars
import ipaddress
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

USER_AGENT = "PulseWatch/1.0 (+https://pulsewatch.prathamshah.dev)"
MAX_URL_LEN = 2048
MAX_REDIRECTS = 3
MAX_BODY = 1_000_000
BLOCKED_SUFFIXES = (".local", ".internal", ".localhost", ".localdomain", ".home.arpa", ".lan", ".intranet", ".corp", ".private")
BLOCKED_NAMES = {"localhost", "ip6-localhost", "ip6-loopback", "metadata", "metadata.google.internal"}


class UnsafeURL(Exception):
    """Raised when a URL is refused. `reason` is safe to show to the user."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


_V4_NETS = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "255.255.255.255/32",
    )
]
_V6_NETS = [
    ipaddress.ip_network(n)
    for n in (
        "::/128",
        "::1/128",
        "::/96",
        "100::/64",
        "2001::/32",
        "2001:2::/48",
        "2001:db8::/32",
        "2001:10::/28",
        "2002::/16",
        "fc00::/7",
        "fe80::/10",
        "fec0::/10",
        "ff00::/8",
    )
]


def ip_is_public(ip: ipaddress._BaseAddress) -> bool:
    """True only for ordinary routable internet addresses."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip_is_public(ip.ipv4_mapped)
        # NAT64 (64:ff9b::/96): judge the embedded IPv4 address
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            return ip_is_public(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip in ipaddress.ip_network("64:ff9b:1::/48"):
            return False
        if any(ip in n for n in _V6_NETS):
            return False
    else:
        if any(ip in n for n in _V4_NETS):
            return False
    return (
        not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)
        and ip.is_global
    )


@dataclass(frozen=True)
class Target:
    url: str
    scheme: str
    host: str
    port: int


class Guard:
    """Holds the policy. Production uses the defaults; tests may relax them explicitly."""

    def __init__(
        self, own_hosts: set[str] | None = None, allow_private: bool = False, allowed_ports: tuple[int, ...] = (80, 443)
    ):
        self.own_hosts = {h.lower() for h in (own_hosts or set()) if h}
        self.allow_private = allow_private
        self.allowed_ports = allowed_ports

    # ---- syntax -------------------------------------------------------
    def parse(self, url: str) -> Target:
        if not isinstance(url, str) or not url or len(url) > MAX_URL_LEN:
            raise UnsafeURL("That address is empty or too long.")
        if any(c in url for c in "\r\n\t \x00") or any(ord(c) < 32 or ord(c) == 127 for c in url):
            raise UnsafeURL("That address contains invalid characters.")
        try:
            p = urlsplit(url)
            port = p.port
            host = p.hostname
        except ValueError:
            raise UnsafeURL("That address is not valid.") from None
        if p.scheme not in ("http", "https"):
            raise UnsafeURL("Only http and https addresses are allowed.")
        if p.username is not None or p.password is not None or "@" in p.netloc:
            raise UnsafeURL("Addresses with a username or password are not allowed.")
        if not host:
            raise UnsafeURL("That address has no host name.")
        try:
            host = host.lower().encode("idna").decode("ascii") if not _is_ip(host) else host.lower()
        except UnicodeError:
            raise UnsafeURL("That host name is not valid.") from None
        host = host.rstrip(".")  # after IDNA: U+3002 and friends have become '.' by now
        if not host:
            raise UnsafeURL("That address has no host name.")
        if port is None:
            port = 443 if p.scheme == "https" else 80
        if port not in self.allowed_ports:
            raise UnsafeURL("Only ports 80 and 443 are allowed.")
        if not self.allow_private:
            if host in BLOCKED_NAMES or host.endswith(BLOCKED_SUFFIXES) or "." not in host and not _is_ip(host):
                raise UnsafeURL("That host name is not allowed.")
        if host in self.own_hosts:
            raise UnsafeURL("That host name is not allowed.")
        return Target(url=url, scheme=p.scheme, host=host, port=port)

    # ---- DNS ----------------------------------------------------------
    async def resolve(self, host: str, port: int) -> list[str]:
        """Resolve and require that EVERY returned address is public. Returns validated IPs."""
        if _is_ip(host):
            infos_ips = [host.strip("[]")]
        else:
            infos = await _lookup(host, port)
            infos_ips = [i[4][0].split("%")[0] for i in infos]
        if not infos_ips:
            raise DnsFailure()
        ips = []
        for raw in dict.fromkeys(infos_ips):
            try:
                ip = ipaddress.ip_address(raw)
            except ValueError:
                raise UnsafeURL("That host resolves to an invalid address.") from None
            if not self.allow_private and not ip_is_public(ip):
                raise UnsafeURL("That host points to a private or reserved network address.")
            ips.append(raw)
        return ips

    async def validate(self, url: str) -> tuple[Target, list[str]]:
        t = self.parse(url)
        return t, await self.resolve(t.host, t.port)


class DnsFailure(Exception):
    pass


class DnsTimeout(Exception):
    """Name server too slow / lookup pool busy: inconclusive, NOT evidence that the site is down."""


_DNS_POOL = ThreadPoolExecutor(max_workers=320, thread_name_prefix="pw-dns")  # separate from DB/mail work
DNS_LIMIT = 4.0  # a lookup that RUNS this long is a real DNS failure for that site (recorded, can go DOWN)
DNS_QUEUE_LIMIT = 3.0  # waiting this long for a free lookup slot says nothing about the site: "inconclusive"
DNS_PER_USER = 8  # concurrent lookups one user may hold (so a few accounts cannot fill the pool)
_use_loop_resolver = False  # tests may switch this on to use the loop's (patchable) resolver


dns_owner: contextvars.ContextVar = contextvars.ContextVar("dns_owner", default=None)
_inflight: dict = {}  # owner -> lookup threads currently held (process-wide, loop independent)
_inflight_lock = threading.Lock()


def _try_take(owner) -> bool:
    with _inflight_lock:
        n = _inflight.get(owner, 0)
        if n >= DNS_PER_USER:
            return False
        _inflight[owner] = n + 1
        return True


def _give_back(owner) -> None:
    with _inflight_lock:
        n = _inflight.get(owner, 0) - 1
        if n <= 0:
            _inflight.pop(owner, None)
        else:
            _inflight[owner] = n


async def _lookup(host: str, port: int):
    """getaddrinfo in a dedicated pool. Guarantees:
    - one user never holds more than DNS_PER_USER pool threads: the slot is released only when the thread has
      really finished (a hung lookup keeps its slot, so it cannot be used to fill the pool);
    - waiting for a slot or a free thread longer than DNS_QUEUE_LIMIT (one shared deadline) is DnsTimeout
      ("inconclusive"); a lookup that RUNS for DNS_LIMIT is a DnsFailure of that site."""
    loop = asyncio.get_running_loop()
    if _use_loop_resolver:
        try:
            return await asyncio.wait_for(loop.getaddrinfo(host, port, type=socket.SOCK_STREAM, family=0), DNS_LIMIT)
        except (socket.gaierror, TimeoutError):
            raise DnsFailure() from None
    deadline = loop.time() + DNS_QUEUE_LIMIT
    owner = dns_owner.get()
    if owner is not None:
        while not _try_take(owner):
            if loop.time() >= deadline:
                raise DnsTimeout()
            await asyncio.sleep(0.05)
    started = loop.create_future()

    def _mark_started():
        if not started.done():
            started.set_result(None)

    def work():
        try:
            loop.call_soon_threadsafe(_mark_started)
        except RuntimeError:
            pass  # loop already closed
        return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)

    def _release(_cf):
        if owner is not None:
            _give_back(owner)  # no event loop needed: works even if the loop that started us is gone

    try:
        cf = _DNS_POOL.submit(work)
    except Exception:
        if owner is not None:
            _give_back(owner)
        raise
    cf.add_done_callback(_release)  # slot is freed when the THREAD finishes (or the queued job is cancelled)
    fut = asyncio.wrap_future(cf, loop=loop)
    fut.add_done_callback(lambda f: f.cancelled() or f.exception())  # silence "exception never retrieved"
    try:
        await asyncio.wait_for(asyncio.shield(started), max(0.0, deadline - loop.time()))
    except BaseException as e:
        cf.cancel()  # not started yet: removes it from the queue
        if isinstance(e, (TimeoutError, asyncio.TimeoutError)):
            raise DnsTimeout() from None
        raise
    try:
        return await asyncio.wait_for(fut, DNS_LIMIT)
    except socket.gaierror:
        raise DnsFailure() from None
    except TimeoutError:
        raise DnsFailure() from None


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


@dataclass
class FetchResult:
    ok: bool
    status_code: int | None = None
    latency_ms: int | None = None
    error_kind: str | None = None  # timeout, dns, connect, tls, status, blocked


_SSL = None


def _ssl_ctx():
    """One TLS context per process: building one per check costs ~6 ms of blocking CPU each."""
    global _SSL
    if _SSL is None:
        import ssl

        _SSL = ssl.create_default_context()
    return _SSL


def _pinned_request(target: Target, ip: str):
    """Build (url, headers, extensions) that connect to `ip` while keeping Host and TLS SNI."""
    netloc_ip = f"[{ip}]" if ":" in ip else ip
    default = 443 if target.scheme == "https" else 80
    port_part = "" if target.port == default else f":{target.port}"
    p = urlsplit(target.url)
    path = p.path or "/"
    if p.query:
        path += "?" + p.query
    url = f"{target.scheme}://{netloc_ip}:{target.port}{path}"
    host_header = target.host + port_part
    headers = {"Host": host_header, "User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Encoding": "identity"}
    ext = {"sni_hostname": target.host} if target.scheme == "https" else {}
    return url, headers, ext


async def fetch(guard: Guard, url: str, total_timeout: float = 10.0, connect_timeout: float = 5.0) -> FetchResult:
    """One uptime check. Never raises; never returns body or headers."""
    start = time.monotonic()
    phase = {"dns": False}

    def ms() -> int:
        return int((time.monotonic() - start) * 1000)

    try:
        async with asyncio.timeout(total_timeout):
            current = url
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(total_timeout, connect=connect_timeout),
                follow_redirects=False,
                verify=_ssl_ctx(),
                trust_env=False,
                limits=httpx.Limits(max_connections=1),
            ) as client:
                for hop in range(MAX_REDIRECTS + 1):
                    phase["dns"] = True
                    target, ips = await guard.validate(current)  # re-validated on every hop
                    phase["dns"] = False
                    pinned_url, headers, ext = _pinned_request(target, ips[0])
                    async with client.stream("GET", pinned_url, headers=headers, extensions=ext) as resp:
                        code = resp.status_code
                        if code in (301, 302, 303, 307, 308):
                            loc = resp.headers.get("location")
                            if not loc:
                                return FetchResult(False, code, ms(), "status")
                            if hop == MAX_REDIRECTS:
                                return FetchResult(False, code, ms(), "status")
                            current = urljoin(current, loc)
                            continue
                        read = 0
                        async for chunk in resp.aiter_raw():
                            read += len(chunk)
                            if read >= MAX_BODY:
                                break
                        ok = 200 <= code <= 399
                        return FetchResult(ok, code, ms(), None if ok else "status")
                return FetchResult(False, None, ms(), "status")
    except UnsafeURL:
        return FetchResult(False, None, ms(), "blocked")
    except DnsFailure:
        return FetchResult(False, None, ms(), "dns")
    except DnsTimeout:
        return FetchResult(False, None, ms(), "inconclusive")
    except (TimeoutError, httpx.TimeoutException):
        # if the clock ran out while we were still waiting on DNS, we learned nothing about the site
        return FetchResult(False, None, ms(), "inconclusive" if phase["dns"] else "timeout")
    except httpx.ConnectError as e:
        return FetchResult(False, None, ms(), "tls" if _is_tls_error(e) else "connect")
    except (httpx.HTTPError, OSError):
        return FetchResult(False, None, ms(), "connect")
    except Exception:  # never raise: one odd site must not break the scheduler
        return FetchResult(False, None, ms(), "connect")


def _is_tls_error(exc: BaseException) -> bool:
    import ssl

    seen = 0
    while exc is not None and seen < 8:
        if isinstance(exc, ssl.SSLError) or "certificate" in str(exc).lower() or "ssl" in str(exc).lower():
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def describe_failure(r: FetchResult) -> str:
    return {
        "timeout": "Timed out",
        "dns": "DNS lookup failed",
        "inconclusive": "Check could not complete",
        "connect": "Could not connect",
        "tls": "TLS/certificate error",
        "blocked": "Address is not allowed",
        "status": f"HTTP status {r.status_code}" if r.status_code else "Bad response",
    }.get(r.error_kind or "", "Check failed")
