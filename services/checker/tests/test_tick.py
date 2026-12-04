"""The scheduler tick end to end: checks, alerts through the notifier, fairness and time limits."""

import asyncio
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from checker_service import tick
from checker_service.reputation import DevStub
from pulsewatch_common.netguard import FetchResult, Guard

from testkit import make_identity_user, make_monitor, monitor_row, q_mon

PORT = 6800
LOCAL = Guard(allow_private=True, allowed_ports=(PORT,))


class Switch:
    code = 200


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/x")
            self.end_headers()
            return
        self.send_response(Switch.code)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


def start_server():
    srv = HTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def server():
    Switch.code = 200
    srv = start_server()
    yield srv
    srv.shutdown()
    srv.server_close()


async def tick_once(**kw):
    kw.setdefault("guard", LOCAL)
    kw.setdefault("providers", [DevStub()])
    return await tick.run_tick(**kw)


async def wait_due():
    await asyncio.sleep(2.2)


def subjects(stack):
    return [m["subject"] for m in stack.mail.outbox]


async def test_e2e_alert_once_recovery_once(stack, server):
    uid = make_identity_user("owner@gmail.com")
    mid = make_monitor(user_id=uid, state="PENDING_REVIEW", next_vet_at=None)
    q_mon("update monitors set next_vet_at = now() where id=%s", (mid,))
    await tick_once()  # vets the new monitor
    assert monitor_row(mid, "state")[0] in ("UNKNOWN", "UP")
    await wait_due()
    await tick_once()
    assert monitor_row(mid, "state")[0] == "UP" and subjects(stack) == []
    server.shutdown()
    server.server_close()  # the site goes down
    for _ in range(3):
        await wait_due()
        await tick_once()
    assert [s for s in subjects(stack) if s.startswith("DOWN")] == ["DOWN: Site"] and len(subjects(stack)) == 1
    assert stack.mail.outbox[0]["to"] == "owner@gmail.com"  # address resolved by the notifier, via identity
    srv = start_server()  # back up
    try:
        await wait_due()
        await tick_once()
        await wait_due()
        await tick_once()
        assert [s for s in subjects(stack) if s.startswith("Recovered")] == ["Recovered: Site"] and len(subjects(stack)) == 2
    finally:
        srv.shutdown()
        srv.server_close()


async def test_status_503_is_down_and_redirect_to_metadata_is_blocked(stack, server):
    from pulsewatch_common.netguard import fetch

    Switch.code = 503
    uid = make_identity_user()
    make_monitor(user_id=uid, state="UNKNOWN")
    await tick_once()
    assert len(stack.mail.outbox) == 1 and "HTTP status 503" in stack.mail.outbox[0]["text"]
    r = await fetch(Guard(allow_private=True, allowed_ports=(PORT,)), f"http://127.0.0.1:{PORT}/redir")
    assert r.error_kind in ("blocked", "status") and not r.ok


async def test_advisory_lock_prevents_overlap(stack, server):
    from checker_service.database import db as cdb
    from sqlalchemy import text

    make_monitor(user_id="u", state="UNKNOWN")
    held = cdb.session()
    held.execute(text("select pg_advisory_xact_lock(:i)"), {"i": tick.LOCK_ID})
    try:
        assert await tick_once() == {"skipped": "another tick is running"}
    finally:
        held.rollback()
        held.close()
    assert (await tick_once())["checked"] == 1


async def test_retries_before_down(stack):
    calls = []

    async def flaky(url):
        calls.append(1)
        return FetchResult(len(calls) == 3, 200 if len(calls) == 3 else None, 5, None if len(calls) == 3 else "timeout")

    r = await tick.check_with_retries(LOCAL, "http://x/", "UP", flaky)
    assert r.ok and len(calls) == 3
    calls.clear()

    async def dead(url):
        calls.append(1)
        return FetchResult(False, None, 5, "timeout")

    r = await tick.check_with_retries(LOCAL, "http://x/", "UP", dead)
    assert not r.ok and len(calls) == 3
    calls.clear()
    await tick.check_with_retries(LOCAL, "http://x/", "DOWN", dead)
    assert len(calls) == 1


async def test_idn_monitor_does_not_break_tick(stack, fake_dns):
    make_monitor(user_id="u", name="idn", url="https://münchen.de/", state="UNKNOWN")
    make_monitor(user_id="u", name="other", url="https://other.example.com/", state="UNKNOWN")

    async def fetcher(url):
        if "münchen" in url:
            raise UnicodeEncodeError("ascii", "ü", 0, 1, "boom")  # a fetch bug must not abort the tick
        return FetchResult(True, 200, 5)

    r = await tick_once(guard=Guard(), fetcher=fetcher)
    assert r["checked"] == 1
    assert q_mon("select last_checked_at is not null from monitors where name='other'")[0][0] is True


class SlowProvider:
    name = "slow"

    async def check(self, url):
        await asyncio.sleep(30)
        return "error"


async def test_slow_reputation_provider_does_not_starve_checks(stack, fake_dns):
    make_monitor(user_id="u", name="a", url="https://a.example.com/", state="UP")
    make_monitor(user_id="u", name="b", url="https://b.example.com/", state="UP")
    make_monitor(user_id="u", name="p", url="https://pend.example.com/", state="PENDING_REVIEW")
    q_mon("update monitors set next_vet_at = now() where name='p'")

    async def ok(url):
        return FetchResult(True, 200, 5)

    t = time.monotonic()
    r = await tick_once(guard=Guard(), providers=[SlowProvider()], fetcher=ok)
    assert r["checked"] == 2 and time.monotonic() - t < 52


async def test_one_user_cannot_starve_another(stack, fake_dns, monkeypatch):
    for i in range(12):
        make_monitor(user_id="a", name=f"a{i}", url=f"https://a{i}.example.com/", state="UP")
    for i in range(3):
        make_monitor(user_id="b", name=f"b{i}", url=f"https://b{i}.example.com/", state="UP")
    q_mon("update monitors set last_checked_at = now() - interval '1 hour' where user_id='a'")
    q_mon("update monitors set last_checked_at = now() - interval '5 minutes' where user_id='b'")
    seen = []

    async def fetcher(url):
        seen.append(url)
        await asyncio.sleep(0.05)
        return FetchResult(True, 200, 5)

    from checker_service import config

    config.set_settings(config.get_settings().model_copy(update={"CHECK_CONCURRENCY": 4}))
    await tick_once(guard=Guard(), fetcher=fetcher)
    assert sum(1 for u in seen[:8] if "//b" in u) >= 3  # b's sites are interleaved, not queued behind all of a's


async def test_repeated_inconclusive_eventually_counts_as_failure(stack):
    """An attacker-made resolver stall must not hide an outage forever."""
    mid = make_monitor(user_id="u", state="UP")

    async def inc(url):
        return FetchResult(False, None, 5, "inconclusive")

    for i in range(tick.INCONCLUSIVE_LIMIT):
        q_mon("update monitors set last_checked_at = now() - interval '1 hour'")
        await tick_once(fetcher=inc)
        if i < tick.INCONCLUSIVE_LIMIT - 1:
            assert monitor_row(mid, "state", "inconclusive_streak") == ("UP", i + 1)
    assert monitor_row(mid, "state")[0] == "DOWN"


async def test_mass_inconclusive_is_not_escalated(stack):
    """Many inconclusive checks in one tick point at OUR resolver, not at the sites."""
    for i in range(30):
        make_monitor(user_id="u", name=f"m{i}", url=f"https://m{i}.example.com/", state="UP")
    q_mon("update monitors set inconclusive_streak = 4")

    async def inc(url):
        await asyncio.sleep(random.random() * 1.0)  # results arrive staggered, like real resolver timeouts
        return FetchResult(False, None, 5, "inconclusive")

    await tick_once(fetcher=inc)
    assert {r[0] for r in q_mon("select state from monitors")} == {"UP"}


async def test_few_inconclusive_still_escalate_after_the_tick(stack):
    for i in range(3):
        make_monitor(user_id="u", name=f"m{i}", url=f"https://m{i}.example.com/", state="UP")
    q_mon("update monitors set inconclusive_streak = 4")

    async def inc(url):
        await asyncio.sleep(0.1)
        return FetchResult(False, None, 5, "inconclusive")

    await tick_once(fetcher=inc)
    rows = q_mon("select state, state_reason from monitors")
    assert {r[0] for r in rows} == {"DOWN"} and rows[0][1] == "DNS lookup failed"


async def test_alerts_queue_even_if_the_notifier_is_unreachable(stack):
    from pulsewatch_common import internal

    uid = make_identity_user()
    make_monitor(user_id=uid, state="UP")
    internal.clear_test_clients()  # notifier unreachable

    async def bad(url):
        return FetchResult(False, 503, 5, "status")

    await tick_once(fetcher=bad)
    rows = q_mon("select kind, sent_at from outbox")
    assert rows == [("down", None)]  # not lost: waits in the outbox for the next tick
