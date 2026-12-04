"""One scheduler tick. Serverless-friendly: stateless, protected by a Postgres advisory lock so two
overlapping invocations can never both run (spec section 5).

Phases, in order, each with its own time budget so that one slow part cannot starve another and the whole
tick ends well inside Vercel's 60 s limit:
  1. rollups + retention (cheap)
  2. uptime checks (all start at once; a check needs <= ~30 s)
  3. vetting of new monitors and reputation re-checks (concurrently with 2, own 15 s limits)
  4. send queued alert emails (outbox), one attempt each, ending before ~52 s
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from pulsewatch_common import netguard
from pulsewatch_common.clock import now
from pulsewatch_common.monitoring_models import ACTIVE_STATES, PAUSED, PENDING_REVIEW, Check, CheckRollup, Monitor, SchedulerState
from pulsewatch_common.netguard import DnsFailure, FetchResult, Guard, UnsafeURL, fetch
from sqlalchemy import delete, select, text

from . import clients, reputation
from . import engine as eng
from .config import get_settings
from .database import db as dbh

log = logging.getLogger("checker.tick")
LOCK_ID = 727274001
RETRY_TIMEOUT = 5.0  # retries are quick confirmations; keeps a fully failing check under ~30 s
TICK_HARD_LIMIT = 52  # seconds; nothing may start after this


def make_guard() -> Guard:
    import os

    s = get_settings()
    own = {s.site_host}
    for v in (os.environ.get("VERCEL_URL"), os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"), os.environ.get("VERCEL_BRANCH_URL")):
        if v:
            own.add(v.lower())
    return Guard(own_hosts=own)


async def check_with_retries(guard: Guard, url: str, state: str, fetcher=None) -> FetchResult:
    """Spec section 2: a failed check is retried twice, 5 s apart, before the site counts as down."""
    s = get_settings()
    if fetcher:
        do_first = do_retry = fetcher
    else:

        def do_first(u):
            return fetch(guard, u, total_timeout=s.CHECK_TIMEOUT_SECONDS)

        def do_retry(u):
            return fetch(guard, u, total_timeout=RETRY_TIMEOUT)

    r = await do_first(url)
    attempts = 1
    while not r.ok and state != "DOWN" and attempts < 3 and r.error_kind not in ("blocked", "inconclusive"):
        await asyncio.sleep(s.RETRY_GAP_SECONDS)
        r = await do_retry(url)
        attempts += 1
    return r


def _apply_check_sync(mid, r):
    with dbh.scope() as db:
        return eng.apply_check(db, mid, r)


INCONCLUSIVE_LIMIT = 5


def _mark_inconclusive_sync(mid) -> int:
    with dbh.scope() as db:
        m = db.get(Monitor, mid, with_for_update=True)
        if m is None:
            return 0
        m.last_attempt_at = now()
        m.inconclusive_streak += 1
        return m.inconclusive_streak


def _reset_streaks_sync(ids):
    with dbh.scope() as db:
        db.execute(text("update monitors set inconclusive_streak = 0 where id = any(:ids)"), {"ids": ids})


def _apply_vetting_sync(mid, local_ok, verdict):
    with dbh.scope() as db:
        eng.apply_vetting(db, mid, local_ok, verdict)


def _apply_recheck_sync(mid, v):
    with dbh.scope() as db:
        return eng.apply_recheck(db, mid, v)


def _interleave(due):
    """Round-robin across users so one user's slow sites cannot starve everyone else."""
    by_user = defaultdict(list)
    for d in due:
        by_user[d[3]].append(d)
    out = []
    while by_user:
        for u in list(by_user):
            out.append(by_user[u].pop(0))
            if not by_user[u]:
                del by_user[u]
    return out


async def run_tick(guard: Guard | None = None, providers=None, fetcher=None) -> dict:
    s = get_settings()
    guard = guard or make_guard()
    providers = providers if providers is not None else reputation.default_providers()
    started = time.monotonic()
    hard = started + TICK_HARD_LIMIT
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=64))
    lock = dbh.session()
    stats = {"checked": 0, "vetted": 0, "rechecked": 0, "emails": 0}
    try:
        # if this invocation is killed, Postgres drops the lock when it times the idle transaction out
        lock.execute(text("set local idle_in_transaction_session_timeout = '90s'"))
        if not lock.scalar(text("select pg_try_advisory_xact_lock(:i)"), {"i": LOCK_ID}):
            return {"skipped": "another tick is running"}
        t0 = now()
        with dbh.scope() as db:
            st = db.get(SchedulerState, 1) or SchedulerState(id=1)
            db.add(st)
            st.last_tick_at = t0

        # 1. rollups + retention
        try:
            await asyncio.to_thread(rollup_and_prune, t0)
        except Exception:
            log.exception("rollup failed")

        # 2. uptime checks
        with dbh.scope() as db:
            due = [(m.id, m.url, m.state, m.user_id) for m in eng.due_for_check(db, t0)]
        due = _interleave(due)
        inconclusive: dict[str, int] = {}
        sem = asyncio.Semaphore(s.CHECK_CONCURRENCY)
        start_cutoff = started + s.TICK_BUDGET_SECONDS

        async def one(mid, url, state, uid):
            async with sem:
                if time.monotonic() > start_cutoff:
                    return  # picked up first by the next tick (oldest check first)
                netguard.dns_owner.set(uid)
                try:
                    async with asyncio.timeout(max(1.0, hard - 17 - time.monotonic())):
                        r = await check_with_retries(guard, url, state, fetcher)
                except Exception:
                    log.warning("check abandoned for a monitor (timeout or error)")
                    return  # not recorded; retried next tick
                if r.error_kind == "inconclusive":
                    # A busy resolver says nothing about the site: no alert now. Streaks are counted here, and the
                    # decision to escalate is made AFTER the whole tick, once we know how many were inconclusive.
                    streak = await asyncio.to_thread(_mark_inconclusive_sync, mid)
                    inconclusive[mid] = streak
                    return
                await asyncio.to_thread(_apply_check_sync, mid, r)
                stats["checked"] += 1

        async def run_checks():
            await asyncio.gather(*(one(*d) for d in due), return_exceptions=True)
            # Many inconclusive results in one tick point at OUR resolver/network, never at the sites: do not
            # escalate then. Otherwise a monitor that stayed inconclusive INCONCLUSIVE_LIMIT times in a row counts
            # as a failed DNS check, so an outage cannot stay hidden forever.
            if len(inconclusive) <= max(10, len(due) // 5):
                for mid, streak in inconclusive.items():
                    if streak >= INCONCLUSIVE_LIMIT and time.monotonic() < hard - 12:
                        try:
                            await asyncio.to_thread(_apply_check_sync, mid, FetchResult(False, None, None, "dns"))
                            stats["checked"] += 1
                        except Exception:
                            log.exception("escalation failed")
            elif inconclusive:
                # our side was struggling: these streaks say nothing about the sites, so start counting again
                await asyncio.to_thread(_reset_streaks_sync, list(inconclusive))
            with dbh.scope() as db:
                db.get(SchedulerState, 1).last_checks_at = now()

        # 3. vetting + reputation re-checks run alongside the checks, each with its own 15 s limit
        with dbh.scope() as db:
            pend = [
                (m.id, m.url)
                for m in db.scalars(
                    select(Monitor)
                    .where(Monitor.state == PENDING_REVIEW, Monitor.next_vet_at <= t0)
                    .order_by(Monitor.next_vet_at)
                    .limit(20)
                )
            ]
            cutoff = t0 - timedelta(hours=s.REPUTATION_RECHECK_HOURS)
            rc = [
                (m.id, m.url)
                for m in db.scalars(
                    select(Monitor)
                    .where(
                        Monitor.state.in_(ACTIVE_STATES + (PAUSED,)),
                        (Monitor.last_reputation_at.is_(None)) | (Monitor.last_reputation_at < cutoff),
                    )
                    .order_by(Monitor.last_reputation_at.asc().nullsfirst())
                    .limit(10)
                )
            ]

        async def vet(mid, url):
            local_ok, verdict = True, "clean"
            try:
                async with asyncio.timeout(15):
                    try:
                        await guard.validate(url)
                    except UnsafeURL:
                        local_ok = False
                    except DnsFailure:
                        local_ok = None
                    if local_ok:
                        verdict = await reputation.assess(providers, url)
            except Exception:
                local_ok, verdict = None, "error"  # fail closed, retried with back-off
            await asyncio.to_thread(_apply_vetting_sync, mid, local_ok, verdict)

        async def recheck(mid, url):
            try:
                async with asyncio.timeout(15):
                    v = await reputation.assess(providers, url)
            except Exception:
                v = "error"
            await asyncio.to_thread(_apply_recheck_sync, mid, v)

        await asyncio.gather(run_checks(), *(vet(i, u) for i, u in pend), *(recheck(i, u) for i, u in rc), return_exceptions=True)
        stats["vetted"], stats["rechecked"] = len(pend), len(rc)

        # 4. ask the notifier to deliver queued alerts (they were written in the same transaction as the state
        #    changes, so nothing is lost if this call fails: they are simply sent on the next tick)
        try:
            budget = max(5, min(40, int(hard - time.monotonic()) - 2))
            stats["emails"] = await asyncio.to_thread(clients.flush_notifier, budget)
        except Exception:
            log.exception("notifier unreachable; alerts stay queued")
        lock.commit()  # releases the advisory lock
    finally:
        lock.close()
    return stats


def rollup_and_prune(t0) -> None:
    s = get_settings()
    with dbh.scope() as db:
        since = t0.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
        db.execute(
            text("""
            insert into check_rollups (monitor_id, hour, total, ok_count, avg_latency_ms, p95_latency_ms)
            select monitor_id, date_trunc('hour', at), count(*), count(*) filter (where ok),
                   avg(latency_ms)::int, (percentile_cont(0.95) within group (order by latency_ms))::int
            from checks where at >= :since group by monitor_id, date_trunc('hour', at)
            on conflict (monitor_id, hour) do update set total=excluded.total, ok_count=excluded.ok_count,
                avg_latency_ms=excluded.avg_latency_ms, p95_latency_ms=excluded.p95_latency_ms
        """),
            {"since": since},
        )
        st = db.get(SchedulerState, 1)
        if st.last_rollup_at is None or t0 - st.last_rollup_at > timedelta(hours=1):
            st.last_rollup_at = t0
            db.execute(delete(Check).where(Check.at < t0 - timedelta(days=s.RAW_RETENTION_DAYS)))
            db.execute(delete(CheckRollup).where(CheckRollup.hour < t0 - timedelta(days=s.ROLLUP_RETENTION_DAYS)))
            db.execute(text("delete from rate_events where at < now() - interval '2 days'"))
