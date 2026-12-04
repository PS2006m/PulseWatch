"""State machine, alert rules and vetting (no network)."""

from datetime import timedelta

from checker_service import engine as eng
from checker_service.database import db as cdb
from pulsewatch_common.clock import now
from pulsewatch_common.netguard import FetchResult

from testkit import make_monitor, monitor_row, q_mon


def apply(mid, ok, code=None, kind=None, t=None):
    with cdb.scope() as s:
        return eng.apply_check(s, mid, FetchResult(ok, code, 50, kind), t)


def test_down_once_recovered_once(stack):
    mid = make_monitor(state="UP")
    assert apply(mid, True, 200) == []
    n = apply(mid, False, 503, "status")
    assert len(n) == 1 and n[0].subject.startswith("DOWN") and "HTTP status 503" in n[0].text and "IST" in n[0].text
    for _ in range(5):
        assert apply(mid, False, 503, "status") == []  # no repeats while down
    n = apply(mid, True, 200)
    assert len(n) == 1 and n[0].subject.startswith("Recovered") and "Outage lasted" in n[0].text
    assert apply(mid, True, 200) == []
    assert q_mon("select count(*), count(ended_at) from incidents") == [(1, 1)]


def test_alerts_carry_a_user_id_never_an_address(stack):
    mid = make_monitor(user_id="user-42", state="UP")
    n = apply(mid, False, 500, "status")
    assert n[0].user_id == "user-42" and not hasattr(n[0], "to")
    row = q_mon("select user_id, subject from outbox")[0]
    assert row[0] == "user-42" and "@" not in row[1]


def test_flap_protection_and_single_notice(stack):
    mid = make_monitor(state="UP")
    subjects = []
    for _ in range(6):
        subjects += [n.subject for n in apply(mid, False, 500, "status")]
        subjects += [n.subject for n in apply(mid, True, 200)]
    assert sum(1 for s in subjects if s.startswith("Flapping")) == 1
    assert sum(1 for s in subjects if s.startswith(("DOWN", "Recovered"))) == 4


def test_flap_notice_is_once_per_day(stack):
    mid = make_monitor(state="UP")
    subjects = []
    for _ in range(12):
        subjects += [n.subject for n in apply(mid, False, 500, "status")]
        subjects += [n.subject for n in apply(mid, True, 200)]
    assert sum(1 for s in subjects if s.startswith("Flapping")) == 1


def test_per_user_daily_cap(stack):
    from checker_service import config

    config.set_settings(config.get_settings().model_copy(update={"ALERT_EMAILS_PER_USER_PER_DAY": 2}))
    ids = [make_monitor(user_id="u", name=f"S{i}", url=f"http://127.0.0.1:6800/{i}", state="UP") for i in range(4)]
    subjects = []
    for mid in ids:
        subjects += [n.subject for n in apply(mid, False, 500, "status")]
    assert [s.split(":")[0] for s in subjects] == ["DOWN", "DOWN", "PulseWatch alert limit reached"]


def test_still_down_is_announced_after_flap_suppression(stack):
    mid = make_monitor(state="UP")
    t = now()
    for _ in range(6):
        apply(mid, False, 500, "status", t)
        apply(mid, True, 200, None, t)
    apply(mid, False, 500, "status", t)  # ends DOWN while suppressed
    q_mon("update incidents set started_at = started_at - interval '3 hours', ended_at = ended_at - interval '3 hours'")
    q_mon("update rate_events set at = at - interval '3 hours'")
    n = apply(mid, False, 500, "status", now())
    assert len(n) == 1 and n[0].subject.startswith("DOWN")
    assert apply(mid, False, 500, "status", now()) == []  # and only once


def test_paused_or_deleted_results_discarded(stack):
    mid = make_monitor(state="PAUSED")
    assert apply(mid, False, 500, "status") == []
    assert apply("nonexistent", False, 500, "status") == []


def test_vetting_transitions(stack):
    mid = make_monitor(state="PENDING_REVIEW")
    with cdb.scope() as s:
        eng.apply_vetting(s, mid, True, "error")
    state, attempts, nxt = monitor_row(mid, "state", "vet_attempts", "next_vet_at")
    assert state == "PENDING_REVIEW" and attempts == 1 and nxt > now()  # fail closed
    with cdb.scope() as s:
        eng.apply_vetting(s, mid, True, "bad")
    state, reason = monitor_row(mid, "state", "state_reason")
    assert state == "REJECTED" and "unsafe" in reason
    mid2 = make_monitor(state="PENDING_REVIEW", url="http://127.0.0.1:6800/b")
    with cdb.scope() as s:
        eng.apply_vetting(s, mid2, True, "clean")
    assert monitor_row(mid2, "state")[0] == "UNKNOWN"


def test_vetting_gives_up_after_24h(stack):
    mid = make_monitor(state="PENDING_REVIEW")
    q_mon("update monitors set created_at = now() - interval '25 hours' where id=%s", (mid,))
    with cdb.scope() as s:
        eng.apply_vetting(s, mid, True, "error")
    state, reason = monitor_row(mid, "state", "state_reason")
    assert state == "REJECTED" and "try again later" in reason


def test_recheck_suspends_once(stack):
    mid = make_monitor(state="DOWN")
    q_mon("insert into incidents (monitor_id, started_at, cause) values (%s, now(), 'x')", (mid,))
    with cdb.scope() as s:
        assert eng.apply_recheck(s, mid, "error") == []
        n = eng.apply_recheck(s, mid, "bad")
        assert len(n) == 1 and "Monitoring stopped" in n[0].subject
        assert eng.apply_recheck(s, mid, "bad") == []
    assert monitor_row(mid, "state")[0] == "SUSPENDED"


def test_recheck_error_backs_off(stack):
    from checker_service.config import get_settings

    mid = make_monitor(state="UP")
    with cdb.scope() as s:
        eng.apply_recheck(s, mid, "error")
    due = monitor_row(mid, "last_reputation_at")[0] + timedelta(hours=get_settings().REPUTATION_RECHECK_HOURS)
    assert 0 < (due - now()).total_seconds() < 16 * 60


def test_inconclusive_monitors_lose_queue_priority(stack):
    a = make_monitor(name="a", url="http://127.0.0.1:6800/a", state="UP")
    b = make_monitor(name="b", url="http://127.0.0.1:6800/b", state="UP")
    q_mon("update monitors set last_attempt_at = now(), last_checked_at = now() - interval '1 hour' where id=%s", (a,))
    q_mon("update monitors set last_checked_at = now() - interval '10 minutes' where id=%s", (b,))
    with cdb.scope() as s:
        assert [m.id for m in eng.due_for_check(s, now())][0] == b
