import asyncio
import unicodedata
from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException
from pulsewatch_common import netguard
from pulsewatch_common.clock import now
from pulsewatch_common.monitoring_models import (
    PAUSED,
    PENDING_REVIEW,
    REJECTED,
    SUSPENDED,
    UNKNOWN,
    Check,
    CheckRollup,
    Incident,
    Monitor,
)
from pulsewatch_common.netguard import DnsFailure, DnsTimeout, UnsafeURL
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..auth import Principal, current_user, get_db
from ..config import get_settings
from ..guard import make_guard
from ..limits import DAY, HOUR, REJECTION_LOCK_COUNT, limiter

router = APIRouter(prefix="/api/monitors")


def normalise_url(url: str) -> str:
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower().encode("idna").decode("ascii").rstrip(".")
    default = 443 if p.scheme == "https" else 80
    netloc = host if (p.port in (None, default)) else f"{host}:{p.port}"
    if ":" in host:
        netloc = f"[{host}]" + ("" if p.port in (None, default) else f":{p.port}")
    return urlunsplit((p.scheme.lower(), netloc, p.path or "/", p.query, ""))


def _bad_name(n: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in n)  # control, bidi/format, line separators


class MonitorIn(BaseModel):
    name: str
    url: str


class MonitorPatch(BaseModel):
    name: str | None = None
    paused: bool | None = None


def monitor_json(m: Monitor, uptime: float | None):
    return {
        "id": m.id,
        "name": m.name,
        "url": m.url,
        "state": m.state,
        "reason": m.state_reason,
        "since": m.state_since,
        "paused": m.paused,
        "last_checked_at": m.last_checked_at,
        "last_status_code": m.last_status_code,
        "last_latency_ms": m.last_latency_ms,
        "last_error": m.last_error,
        "uptime_24h": uptime,
    }


def uptime24(session, ids):
    if not ids:
        return {}
    rows = session.execute(
        select(Check.monitor_id, func.count(), func.count().filter(Check.ok))
        .where(Check.monitor_id.in_(ids), Check.at > now() - DAY)
        .group_by(Check.monitor_id)
    ).all()
    return {r[0]: round(100.0 * r[2] / r[1], 2) for r in rows if r[1]}


def own_monitor(session, user: Principal, mid: str) -> Monitor:
    m = session.scalar(select(Monitor).where(Monitor.id == mid, Monitor.user_id == user.user_id))
    if not m:
        raise HTTPException(404, "Not found.")
    return m


@router.get("")
def list_monitors(user: Principal = Depends(current_user), session: Session = Depends(get_db)):
    ms = list(session.scalars(select(Monitor).where(Monitor.user_id == user.user_id).order_by(Monitor.created_at)))
    up = uptime24(session, [m.id for m in ms])
    return {
        "monitors": [monitor_json(m, up.get(m.id)) for m in ms],
        "used": len(ms),
        "limit": get_settings().MAX_MONITORS_PER_USER,
    }


@router.get("/usage")
def usage(user: Principal = Depends(current_user), session: Session = Depends(get_db)):
    used = session.scalar(select(func.count()).select_from(Monitor).where(Monitor.user_id == user.user_id)) or 0
    return {"used": used, "limit": get_settings().MAX_MONITORS_PER_USER}


@router.post("", status_code=201)
def add_monitor(body: MonitorIn, user: Principal = Depends(current_user), session: Session = Depends(get_db)):
    s = get_settings()
    uid = user.user_id
    name = body.name.strip()
    if not 1 <= len(name) <= 60 or _bad_name(name):
        raise HTTPException(400, "Name must be 1 to 60 characters, without control characters.")
    if not limiter.hit(f"addmon:{uid}", 10, HOUR):
        raise HTTPException(429, "You are adding sites too quickly. Try again in an hour.")
    if limiter.count(f"reject:{uid}", DAY) >= REJECTION_LOCK_COUNT:
        raise HTTPException(429, "Adding new sites is paused for 24 hours after repeated rejected addresses.")
    guard = make_guard()
    try:
        guard.parse(body.url.strip())  # refuses credentials, bad ports and odd schemes before any normalising
        url = normalise_url(body.url)

        async def _check():
            netguard.dns_owner.set(uid)
            return await guard.validate(url)

        asyncio.run(_check())
    except UnsafeURL as e:
        limiter.record(f"reject:{uid}")
        raise HTTPException(400, e.reason) from None
    except DnsFailure:
        raise HTTPException(400, "That host name could not be found. Check the spelling.") from None
    except DnsTimeout:
        raise HTTPException(503, "Could not look up that address right now. Please try again.") from None
    # serialise per user and globally so the 21st / 301st site can never slip through
    session.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"quota:{uid}"})
    session.execute(text("select pg_advisory_xact_lock(727274002)"))
    used = session.scalar(select(func.count()).select_from(Monitor).where(Monitor.user_id == uid)) or 0
    if used >= s.MAX_MONITORS_PER_USER:
        raise HTTPException(400, f"You have reached the limit of {s.MAX_MONITORS_PER_USER} sites. Delete one to add another.")
    if (session.scalar(text("select global_monitor_count()")) or 0) >= s.MAX_TOTAL_MONITORS:
        raise HTTPException(503, "PulseWatch is at capacity right now. Please try again later.")
    if session.scalar(select(Monitor.id).where(Monitor.user_id == uid, Monitor.url == url)):
        raise HTTPException(400, "You are already monitoring that address.")
    m = Monitor(user_id=uid, name=name, url=url, state=PENDING_REVIEW, next_vet_at=now())
    session.add(m)
    session.flush()
    return monitor_json(m, None)


@router.patch("/{mid}")
def patch_monitor(mid: str, body: MonitorPatch, user: Principal = Depends(current_user), session: Session = Depends(get_db)):
    m = session.scalar(select(Monitor).where(Monitor.id == mid, Monitor.user_id == user.user_id).with_for_update())
    if not m:
        raise HTTPException(404, "Not found.")
    if body.name is not None:
        n = body.name.strip()
        if not 1 <= len(n) <= 60 or _bad_name(n):
            raise HTTPException(400, "Name must be 1 to 60 characters, without control characters.")
        m.name = n
    if body.paused is not None and body.paused != m.paused:
        if m.state in (PENDING_REVIEW, REJECTED, SUSPENDED):
            raise HTTPException(400, "This site cannot be paused right now.")
        t = now()
        if body.paused:
            inc = session.scalar(select(Incident).where(Incident.monitor_id == m.id, Incident.ended_at.is_(None)))
            if inc is not None:
                inc.ended_at = t
            m.paused, m.state, m.state_since, m.state_reason, m.alerted_state = True, PAUSED, t, None, None
        else:
            m.paused, m.state, m.state_since, m.inconclusive_streak = False, UNKNOWN, t, 0
    return monitor_json(m, None)


@router.delete("/{mid}")
def delete_monitor(mid: str, user: Principal = Depends(current_user), session: Session = Depends(get_db)):
    session.delete(own_monitor(session, user, mid))
    return {"ok": True}


@router.get("/{mid}/history")
def history(mid: str, range: str = "24h", user: Principal = Depends(current_user), session: Session = Depends(get_db)):
    m = own_monitor(session, user, mid)
    if range not in ("24h", "7d", "30d"):
        raise HTTPException(400, "range must be 24h, 7d or 30d")
    t = now()
    day = timedelta(days=1)
    if range == "24h":
        rows = session.execute(
            text("""
            select to_timestamp(floor(extract(epoch from at)/300)*300) as b, count(*), count(*) filter (where ok),
                   avg(latency_ms)::int from checks where monitor_id=:m and at > :since group by b order by b"""),
            {"m": mid, "since": t - day},
        ).all()
        pts = [{"t": r[0], "up_pct": round(100.0 * r[2] / r[1], 2), "avg_ms": r[3]} for r in rows]
        total, okc = (sum(r[1] for r in rows), sum(r[2] for r in rows))
    else:
        days = 7 if range == "7d" else 30
        rows = (
            session.execute(
                select(CheckRollup)
                .where(CheckRollup.monitor_id == mid, CheckRollup.hour > t - timedelta(days=days))
                .order_by(CheckRollup.hour)
            )
            .scalars()
            .all()
        )
        pts = [
            {
                "t": r.hour,
                "up_pct": round(100.0 * r.ok_count / r.total, 2),
                "avg_ms": r.avg_latency_ms,
                "p95_ms": r.p95_latency_ms,
            }
            for r in rows
            if r.total
        ]
        total, okc = sum(r.total for r in rows), sum(r.ok_count for r in rows)
    days = {"24h": 1, "7d": 7, "30d": 30}[range]
    incs = session.scalars(
        select(Incident)
        .where(Incident.monitor_id == mid, Incident.started_at > t - timedelta(days=days))
        .order_by(Incident.started_at.desc())
        .limit(50)
    ).all()
    return {
        "range": range,
        "points": pts,
        "uptime_pct": round(100.0 * okc / total, 2) if total else None,
        "incidents": [{"started_at": i.started_at, "ended_at": i.ended_at, "cause": i.cause} for i in incs],
        "monitor": monitor_json(m, None),
    }
