"""Delivery of queued alerts (the transactional outbox written by the checker)."""

import logging
import time

from pulsewatch_common.clock import now
from pulsewatch_common.internal import ServiceClient
from sqlalchemy import text

from .config import get_settings
from .database import db

log = logging.getLogger("notifier.outbox")
OUTBOX_MAX_AGE_HOURS = 24


def identity() -> ServiceClient:
    s = get_settings()
    return ServiceClient("identity", "notifier", s.internal_base, s.EDGE_KEY_IDENTITY_NOTIFIER)


def lookup_emails(user_ids: list[str]) -> dict[str, str] | None:
    """Ask the identity service for the addresses of these users. None if it cannot be reached."""
    if not user_ids:
        return {}
    try:
        r = identity().request("POST", "/internal/identity/v1/users/emails", {"user_ids": user_ids})
        if r.status_code >= 300:
            log.error("identity refused e-mail lookup: %s", r.status_code)
            return None
        return r.json()["emails"]
    except Exception:
        log.exception("identity unreachable")
        return None


def _expire(session) -> None:
    """Rows still unsent after 24 h are dropped. If a DOWN alert expires unsent, the monitor is marked 'not
    announced' so the next check announces it again; its own 'Recovered' rows go with it."""
    expired = session.execute(
        text(
            "select id, monitor_id, kind from outbox "
            "where sent_at is null and created_at < now() - make_interval(hours => :h) order by id"
        ),
        {"h": OUTBOX_MAX_AGE_HOURS},
    ).all()
    gone = {r[0] for r in expired}
    for oid, monitor_id, kind in expired:
        if monitor_id and kind == "down":
            next_down = session.execute(
                text("select min(id) from outbox where monitor_id = :m and kind = 'down' and sent_at is null and id > :i"),
                {"m": monitor_id, "i": oid},
            ).scalar()
            ups = (
                session.execute(
                    text(
                        "select id from outbox where monitor_id = :m and kind = 'up' and sent_at is null and id > :i "
                        "and (cast(:n as bigint) is null or id < :n)"
                    ),
                    {"m": monitor_id, "i": oid, "n": next_down},
                )
                .scalars()
                .all()
            )
            gone.update(ups)
            if next_down is None:
                session.execute(
                    text("update monitors set alerted_state = null where id = :m and alerted_state = 'DOWN'"), {"m": monitor_id}
                )
    if gone:
        session.execute(text("delete from outbox where id = any(:ids)"), {"ids": list(gone)})
    session.execute(text("delete from outbox where sent_at < now() - interval '1 day'"))


def flush(mailer, deadline: float) -> int:
    """Send queued alerts, one attempt per row per call, round-robin across recipients so one noisy account
    cannot delay anyone else. Failures back off (1, 2, 4 ... 30 min) and are retried for up to 24 h."""
    sent = 0
    last_send = 0.0
    with db.scope() as session:
        _expire(session)
        rows = session.execute(
            text("""
            select id, user_id from (
              select id, user_id, row_number() over (partition by user_id order by id) rn from outbox o
              where sent_at is null and next_attempt_at <= now()
                and not exists (select 1 from outbox o2 where o2.monitor_id = o.monitor_id and o2.sent_at is null
                                and o2.id < o.id)) q  -- never send "recovered" before its "down"
            order by rn, id limit 60""")
        ).all()
    if not rows:
        return 0
    emails = lookup_emails(sorted({r[1] for r in rows}))
    if emails is None:
        return 0  # identity unavailable: leave everything queued, try again next time
    for oid, user_id in rows:
        if time.monotonic() > deadline:
            break  # a send needs <= ~7 s; the caller chose the deadline so the whole tick ends before 60 s
        to = emails.get(user_id)
        with db.scope() as session:  # claim first: if killed mid-send the row backs off instead of looping
            row = session.execute(
                text(
                    "select attempts, next_attempt_at, subject, body, extract(epoch from created_at)::bigint, sent_at "
                    "from outbox where id = :i for update skip locked"
                ),
                {"i": oid},
            ).first()
            if row is None or row[5] is not None or row[1] > now():
                continue
            if to is None:  # the account was deleted: nothing to send
                session.execute(text("update outbox set sent_at = now() where id = :i"), {"i": oid})
                continue
            attempt_no = row[0] + 1
            prev_attempt_at = row[1]
            subj, body, created = row[2], row[3], row[4]
            session.execute(
                text("update outbox set attempts = :a, next_attempt_at = now() + make_interval(secs => :b) where id = :i"),
                {"a": attempt_no, "b": min(60 * 2 ** (attempt_no - 1), 1800), "i": oid},
            )
        wait = getattr(mailer, "min_interval", 0) - (time.monotonic() - last_send)
        if wait > 0:
            time.sleep(wait)
        last_send = time.monotonic()
        try:
            ok = mailer.send(to, subj, body, attempts=1, timeout=5, idem=f"outbox-{oid}-{created}")
        except Exception:
            log.exception("mail send raised")
            ok = False
        err = getattr(mailer, "last_error", None)
        if not ok and err == "rate_limited":
            with db.scope() as session:  # the provider is just busy: undo the claim and stop for now
                session.execute(
                    text("update outbox set attempts = attempts - 1, next_attempt_at = :p where id = :i"),
                    {"p": prev_attempt_at, "i": oid},
                )
            break
        if not ok and err == "permanent" and attempt_no >= 3:
            # 400/422 three times in a row: the message itself is bad (e.g. invalid recipient). Give up rather
            # than loop for a day. (A wrong MAIL_FROM also lands here; the log line is the signal to fix it.)
            log.error("outbox row %s rejected by the mail provider %s times; dropping", oid, attempt_no)
            ok = True
        if ok:
            with db.scope() as session:
                session.execute(text("update outbox set sent_at = now() where id = :i"), {"i": oid})
            sent += 1
    return sent
