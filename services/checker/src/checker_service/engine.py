"""State machine, alert rules and vetting logic (spec sections 5 and 6A). Pure DB logic, no network."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from pulsewatch_common.clock import now
from pulsewatch_common.monitoring_models import (
    ACTIVE_STATES,
    DOWN,
    PAUSED,
    PENDING_REVIEW,
    REJECTED,
    SUSPENDED,
    UNKNOWN,
    UP,
    Check,
    Incident,
    Monitor,
    Outbox,
)
from pulsewatch_common.netguard import FetchResult, describe_failure
from sqlalchemy import func, or_, select, text

from . import messages
from .config import get_settings
from .limits import limiter as ratelimit

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
FLAP_MAX = 4


@dataclass
class Notice:
    user_id: str
    subject: str
    text: str
    monitor_id: str | None = None
    kind: str = "other"


def queue(db, notices: list[Notice]) -> list[Notice]:
    """Persist alerts in the same transaction as the state change (see models.Outbox)."""
    for n in notices:
        db.add(Outbox(user_id=n.user_id, subject=n.subject, body=n.text, monitor_id=n.monitor_id, kind=n.kind))
    return notices


def dashboard(monitor_id: str | None = None) -> str:
    base = get_settings().SITE_URL.rstrip("/")
    return f"{base}/monitors/{monitor_id}" if monitor_id else base


def _gate(db, user_id: str, m: Monitor, t: datetime) -> str:
    """Decide whether an alert may be emailed: 'send', 'flap' (first suppressed) or 'drop'."""
    s = get_settings()
    db.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"alert:{user_id}"})  # serialise per user
    transitions = (
        db.scalar(select(func.count()).select_from(Incident).where(Incident.monitor_id == m.id, Incident.started_at > t - HOUR))
        or 0
    )
    transitions += (
        db.scalar(select(func.count()).select_from(Incident).where(Incident.monitor_id == m.id, Incident.ended_at > t - HOUR))
        or 0
    )
    capped = ratelimit.count(f"alert:{user_id}", DAY, db) >= s.ALERT_EMAILS_PER_USER_PER_DAY
    if transitions > FLAP_MAX:
        # one flapping notice per monitor per day, and it counts against the user's daily cap
        if not capped and ratelimit.count(f"flapnotice:{m.id}", DAY, db) == 0:
            ratelimit.record(f"flapnotice:{m.id}", db)
            ratelimit.record(f"alert:{user_id}", db)
            return "flap"
        return "drop"
    if capped:
        if ratelimit.count(f"limitnotice:{user_id}", DAY, db) == 0:
            ratelimit.record(f"limitnotice:{user_id}", db)
            return "limit"
        return "drop"
    ratelimit.record(f"alert:{user_id}", db)
    return "send"


def apply_check(db, monitor_id: str, result: FetchResult, t: datetime | None = None) -> list[Notice]:
    """Record one (final) check outcome and run the state machine. Returns emails to send after commit.

    `alerted_state` remembers what we last emailed (DOWN or UP). If an alert was suppressed (flapping or the
    daily cap), the next check after the suppression ends sends the *current* state, so a site that is still down
    is never left unannounced."""
    t = t or now()
    s = get_settings()
    m = db.scalar(select(Monitor).where(Monitor.id == monitor_id).with_for_update())
    if m is None or m.paused or m.state not in ACTIVE_STATES:
        return []  # deleted, paused or quarantined while the check was running: discard
    db.add(
        Check(
            monitor_id=m.id,
            at=t,
            ok=result.ok,
            status_code=result.status_code,
            latency_ms=result.latency_ms,
            error_kind=result.error_kind,
        )
    )
    m.last_checked_at = t
    m.inconclusive_streak = 0
    m.last_status_code = result.status_code
    m.last_latency_ms = result.latency_ms
    m.last_error = result.error_kind
    if result.ok:
        if m.state == DOWN:
            inc = db.scalar(
                select(Incident)
                .where(Incident.monitor_id == m.id, Incident.ended_at.is_(None))
                .order_by(Incident.id.desc())
                .limit(1)
            )
            if inc is not None:
                inc.ended_at = t
            m.state, m.state_since, m.state_reason = UP, t, None
        elif m.state == UNKNOWN:
            m.state, m.state_since = UP, t
    elif m.state in (UP, UNKNOWN):
        reason = describe_failure(result)
        m.state, m.state_since, m.state_reason = DOWN, t, reason
        db.add(Incident(monitor_id=m.id, started_at=t, cause=reason))
    db.flush()

    notices: list[Notice] = []
    want = None
    if m.state == DOWN and m.alerted_state != "DOWN":
        want = "DOWN"
    elif m.state == UP and m.alerted_state == "DOWN":
        want = "UP"
    if want:
        verdict = _gate(db, m.user_id, m, t)
        if verdict == "send":
            m.alerted_state = want
            if want == "DOWN":
                subj, body = messages.down_message(
                    m.name, m.url, m.state_since, m.state_reason or "Check failed", dashboard(m.id)
                )
            else:
                inc = db.scalar(select(Incident).where(Incident.monitor_id == m.id).order_by(Incident.id.desc()).limit(1))
                started = inc.started_at if inc else t
                subj, body = messages.recovered_message(m.name, m.url, t, (t - started).total_seconds(), dashboard(m.id))
            notices.append(Notice(m.user_id, subj, body, m.id, "down" if want == "DOWN" else "up"))
        elif verdict == "flap":
            subj, body = messages.flapping_message(m.name, m.url, dashboard(m.id))
            notices.append(Notice(m.user_id, subj, body, m.id))
        elif verdict == "limit":
            subj, body = messages.limit_message(s.ALERT_EMAILS_PER_USER_PER_DAY, dashboard())
            notices.append(Notice(m.user_id, subj, body, m.id))
    return queue(db, notices)


def close_open_incident(db, m: Monitor, t: datetime) -> None:
    inc = db.scalar(select(Incident).where(Incident.monitor_id == m.id, Incident.ended_at.is_(None)))
    if inc is not None:
        inc.ended_at = t


# ---- vetting -------------------------------------------------------------
BACKOFF_MINUTES = [1, 5, 30]  # then hourly
GIVE_UP = timedelta(hours=24)
REJECTION_LOCK_COUNT = 3


def schedule_retry(m: Monitor, t: datetime) -> None:
    m.vet_attempts += 1
    if t - m.created_at > GIVE_UP:
        m.state, m.state_since = REJECTED, t
        m.state_reason = "We could not verify this address. Please try again later."
        m.next_vet_at = None
        return
    minutes = BACKOFF_MINUTES[m.vet_attempts - 1] if m.vet_attempts <= len(BACKOFF_MINUTES) else 60
    m.next_vet_at = t + timedelta(minutes=minutes)


def apply_vetting(db, monitor_id: str, local_ok: bool | None, verdict: str, t: datetime | None = None) -> None:
    """local_ok: True/False from section-6 rules, None when DNS could not be answered (retry).
    verdict: 'clean' | 'bad' | 'error' from the reputation providers."""
    t = t or now()
    m = db.scalar(select(Monitor).where(Monitor.id == monitor_id).with_for_update())
    if m is None or m.state != PENDING_REVIEW:
        return
    if local_ok is False:
        m.state, m.state_since, m.next_vet_at = REJECTED, t, None
        m.state_reason = "This address is not allowed (it points to a private or reserved network)."
        ratelimit.record(f"reject:{m.user_id}", db)
    elif local_ok is None or verdict == "error":
        schedule_retry(m, t)
    elif verdict == "bad":
        m.state, m.state_since, m.next_vet_at = REJECTED, t, None
        m.state_reason = "This address is flagged as unsafe by a security service."
        ratelimit.record(f"reject:{m.user_id}", db)
    else:
        m.state, m.state_since, m.next_vet_at = UNKNOWN, t, None
        m.last_reputation_at = t
        m.state_reason = None


def apply_recheck(db, monitor_id: str, verdict: str, t: datetime | None = None) -> list[Notice]:
    t = t or now()
    m = db.scalar(select(Monitor).where(Monitor.id == monitor_id).with_for_update())
    if m is None or m.state not in ACTIVE_STATES + (PAUSED,):
        return []
    if verdict == "clean":
        m.last_reputation_at = t
        return []
    if verdict == "bad":
        close_open_incident(db, m, t)
        m.state, m.state_since = SUSPENDED, t
        m.state_reason = "This address is now flagged as unsafe by a security service."
        subj, body = messages.suspended_message(m.name, m.url, dashboard(m.id))
        return queue(db, [Notice(m.user_id, subj, body, m.id)])
    # error: retry in ~15 minutes instead of on every tick (also stops one bad lookup blocking the queue)
    m.last_reputation_at = t - timedelta(hours=get_settings().REPUTATION_RECHECK_HOURS) + timedelta(minutes=15)
    return []


def due_for_check(db, t: datetime, limit: int = 500) -> list[Monitor]:
    interval = timedelta(seconds=get_settings().CHECK_INTERVAL_SECONDS)
    cutoff = t - interval + timedelta(seconds=2)
    return list(
        db.scalars(
            select(Monitor)
            .where(
                Monitor.state.in_(ACTIVE_STATES),
                Monitor.paused.is_(False),
                or_(Monitor.last_checked_at.is_(None), Monitor.last_checked_at <= cutoff),
            )
            .order_by(func.greatest(Monitor.last_checked_at, Monitor.last_attempt_at).asc().nullsfirst())
            .limit(limit)
        )
    )
