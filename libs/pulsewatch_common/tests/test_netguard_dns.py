"""DNS lookup isolation, IDN handling and name blocklists of the URL safety module."""

import asyncio
import socket
import time

import pytest
from pulsewatch_common import netguard
from pulsewatch_common.netguard import Guard, UnsafeURL, fetch

_real = socket.getaddrinfo


def _slow_for_example(delay):
    def f(host, *a, **k):
        if isinstance(host, str) and host.endswith(".example.com"):
            time.sleep(delay)
            return []
        return _real(host, *a, **k)

    return f


async def test_lookup_that_really_runs_slow_is_a_dns_failure(monkeypatch):
    """A lookup that itself takes >= DNS_LIMIT is that site's DNS failure (recorded, can go DOWN)."""
    monkeypatch.setattr(netguard, "DNS_LIMIT", 0.3)
    monkeypatch.setattr(netguard, "_use_loop_resolver", False)
    monkeypatch.setattr(socket, "getaddrinfo", _slow_for_example(2))
    r = await netguard.fetch(Guard(), "https://slowdns.example.com/")
    assert r.error_kind == "dns"


async def test_waiting_for_a_lookup_slot_is_inconclusive(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(netguard, "_DNS_POOL", ThreadPoolExecutor(max_workers=1))
    monkeypatch.setattr(netguard, "DNS_QUEUE_LIMIT", 0.3)
    monkeypatch.setattr(netguard, "_use_loop_resolver", False)
    monkeypatch.setattr(socket, "getaddrinfo", _slow_for_example(1.5))
    blocker = asyncio.create_task(netguard.fetch(Guard(), "https://block.example.com/"))
    await asyncio.sleep(0.1)
    r = await netguard.fetch(Guard(), "https://victim.example.com/")
    assert r.error_kind == "inconclusive"
    await blocker


async def test_per_user_dns_cap_keeps_pool_available(monkeypatch):
    monkeypatch.setattr(netguard, "DNS_PER_USER", 2)
    monkeypatch.setattr(netguard, "DNS_QUEUE_LIMIT", 0.3)
    monkeypatch.setattr(netguard, "_use_loop_resolver", False)
    monkeypatch.setattr(socket, "getaddrinfo", _slow_for_example(1.0))

    async def as_user(u, host):
        netguard.dns_owner.set(u)
        return await netguard.fetch(Guard(), f"https://{host}.example.com/")

    hogs = [asyncio.create_task(as_user("attacker", f"a{i}")) for i in range(6)]
    await asyncio.sleep(0.1)
    # the attacker holds only 2 lookup threads; the pool (128) is free for everyone else
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *a, **k: (
            [(socket.AF_INET, 1, 6, "", ("93.184.216.34", 80))]
            if host == "ok.example.com"
            else _slow_for_example(1.0)(host, *a, **k)
        ),
    )
    r = await as_user("victim", "ok")
    assert r.error_kind != "inconclusive"
    await asyncio.gather(*hogs)


async def test_dns_stall_does_not_block_db_work(monkeypatch):
    """DNS runs in its own pool, so hung lookups cannot delay check writes or the outbox flush."""
    monkeypatch.setattr(netguard, "DNS_LIMIT", 0.2)
    monkeypatch.setattr(netguard, "_use_loop_resolver", False)
    monkeypatch.setattr(socket, "getaddrinfo", _slow_for_example(3))
    hung = [asyncio.create_task(netguard.fetch(Guard(), f"https://h{i}.example.com/")) for i in range(100)]
    t = time.monotonic()
    await asyncio.to_thread(lambda: None)
    assert time.monotonic() - t < 0.5
    await asyncio.gather(*hung)


async def test_user_slot_is_held_until_the_thread_really_finishes(monkeypatch):
    """A hung lookup keeps its per-user slot, so one user can never hold more than DNS_PER_USER threads."""
    monkeypatch.setattr(netguard, "DNS_PER_USER", 2)
    monkeypatch.setattr(netguard, "DNS_LIMIT", 0.2)
    monkeypatch.setattr(netguard, "DNS_QUEUE_LIMIT", 0.3)
    monkeypatch.setattr(netguard, "_use_loop_resolver", False)
    monkeypatch.setattr(socket, "getaddrinfo", _slow_for_example(1.5))
    netguard._inflight.clear()

    async def go(host):
        netguard.dns_owner.set("attacker")
        return await netguard.fetch(Guard(), f"https://{host}.example.com/")

    first = await asyncio.gather(go("a"), go("b"))
    assert [r.error_kind for r in first] == ["dns", "dns"]  # ran too long: real DNS failure
    await asyncio.sleep(0.3)  # their 2 threads are STILL hung (1.5 s), so both slots are still taken
    third = await go("c")
    assert third.error_kind == "inconclusive"  # waited for a slot, learned nothing
    await asyncio.sleep(1.5)  # threads finished -> slots come back
    assert (await go("d")).error_kind == "dns"


async def test_clock_running_out_during_dns_is_inconclusive(monkeypatch):
    monkeypatch.setattr(netguard, "_use_loop_resolver", False)
    monkeypatch.setattr(netguard, "DNS_LIMIT", 5)
    monkeypatch.setattr(socket, "getaddrinfo", _slow_for_example(2))
    r = await netguard.fetch(Guard(), "https://x.example.com/", total_timeout=0.4)
    assert r.error_kind == "inconclusive"


def test_dns_slots_survive_loop_changes():
    """Per-user counters are process-wide and need no event loop to be released."""
    netguard._inflight.clear()
    for _ in range(netguard.DNS_PER_USER):
        assert netguard._try_take("u")
    assert not netguard._try_take("u")
    netguard._give_back("u")  # called from a worker thread / dead loop: plain lock, no loop needed
    assert netguard._try_take("u")
    for _ in range(netguard.DNS_PER_USER):
        netguard._give_back("u")
    assert "u" not in netguard._inflight


def test_idn_host_is_ascii_for_pinning():
    g = Guard()
    t = g.parse("https://münchen.de/")
    assert t.host == "xn--mnchen-3ya.de"


async def test_fetch_never_raises(monkeypatch):
    async def boom(self, url):
        raise ValueError("x")

    monkeypatch.setattr(Guard, "validate", boom)
    r = await fetch(Guard(), "http://example.com/")
    assert r.ok is False


@pytest.mark.parametrize("host", ["own.test。", "own.test.", "OWN.TEST", "own.test­", "metadata.google.internal­", "foo.localhost​"])
def test_blocklists_apply_after_idna(host):
    g = Guard(own_hosts={"own.test"}, allow_private=False)
    with pytest.raises(UnsafeURL):
        g.parse(f"http://{host}/x")
