"""Delivery of queued alerts: ordering, retries, back-off, expiry and recipient lookup."""

import time

from notifier_service import mailer as mail
from notifier_service import outbox

from testkit import make_identity_user, make_monitor, monitor_row, q_mon

FAR = lambda: time.monotonic() + 30  # noqa: E731


def add_row(user_id, subject, kind="other", monitor_id=None, **cols):
    fields = {"user_id": user_id, "monitor_id": monitor_id, "subject": subject, "body": "b", "kind": kind}
    q_mon(
        "insert into outbox (user_id, monitor_id, subject, body, kind, created_at, attempts, next_attempt_at) "
        "values (%s, %s, %s, %s, %s, now(), 0, now())",
        tuple(fields.values()),
    )


def row(subject):
    return q_mon("select attempts, sent_at is not null, next_attempt_at > now() from outbox where subject=%s", (subject,))[0]


def test_failed_send_is_retried_with_backoff_never_dropped(stack):
    class Flaky(mail.Mailer):
        n = 0

        def send(self, to, subject, text, attempts=3, timeout=10, idem=None):
            Flaky.n += 1
            Flaky.idem = idem
            return Flaky.n > 2  # first two sends fail

    box = Flaky(keep=True)
    uid = make_identity_user()
    add_row(uid, "DOWN: x", "down")
    outbox.flush(box, FAR())
    assert row("DOWN: x") == (1, False, True)  # one attempt, backing off
    outbox.flush(box, FAR())
    assert Flaky.n == 1  # still backing off: not retried yet
    for _ in range(2):
        q_mon("update outbox set next_attempt_at = now() - interval '1 second'")
        outbox.flush(box, FAR())
    assert row("DOWN: x")[1] is True and Flaky.n == 3 and Flaky.idem.startswith("outbox-")


def test_recovered_never_sent_before_down(stack):
    uid = make_identity_user()
    mid = make_monitor(user_id=uid, state="UP")
    add_row(uid, "DOWN", "down", mid)
    add_row(uid, "Recovered", "up", mid)

    class FailFirst(mail.Mailer):
        n = 0
        sent = []

        def send(self, to, subject, text, **k):
            FailFirst.n += 1
            FailFirst.sent.append(subject)
            return FailFirst.n > 1

    outbox.flush(FailFirst(keep=True), FAR())
    assert FailFirst.sent == ["DOWN"]  # DOWN failed -> Recovered waits behind it
    q_mon("update outbox set next_attempt_at = now() - interval '1 s'")
    box = mail.Mailer(keep=True)
    outbox.flush(box, FAR())
    assert [m["subject"] for m in box.outbox] == ["DOWN"]
    outbox.flush(box, FAR())
    assert [m["subject"] for m in box.outbox] == ["DOWN", "Recovered"]


def test_rate_limit_undoes_claim_and_stops(stack):
    uid = make_identity_user()
    add_row(uid, "A", "down")
    add_row(uid, "B")

    class Limited(mail.Mailer):
        def send(self, *a, **k):
            self.last_error = "rate_limited"
            return False

    outbox.flush(Limited(keep=True), FAR())
    assert q_mon("select attempts from outbox order by id") == [(0,), (0,)]  # claim undone; no back-off penalty


def test_permanent_error_is_dropped_only_after_three_attempts(stack):
    uid = make_identity_user()
    add_row(uid, "A", "down")

    class Perm(mail.Mailer):
        def send(self, *a, **k):
            self.last_error = "permanent"
            return False

    for _ in range(3):
        q_mon("update outbox set next_attempt_at = now() - interval '1 s'")
        assert q_mon("select sent_at is null from outbox")[0][0] is True
        outbox.flush(Perm(keep=True), FAR())
    assert q_mon("select sent_at is not null from outbox")[0][0] is True


def test_expired_non_down_row_does_not_reset_alerted_state(stack):
    uid = make_identity_user()
    mid = make_monitor(user_id=uid, state="DOWN", alerted_state="DOWN")
    add_row(uid, "Flapping", "other", mid)
    q_mon("update outbox set created_at = now() - interval '25 hours'")
    outbox.flush(mail.Mailer(), FAR())
    assert monitor_row(mid, "alerted_state")[0] == "DOWN"


def test_expired_down_alert_resets_state_so_it_is_announced_again(stack):
    uid = make_identity_user()
    mid = make_monitor(user_id=uid, state="DOWN", alerted_state="DOWN")
    add_row(uid, "DOWN: x", "down", mid)
    q_mon("update outbox set created_at = now() - interval '25 hours'")
    outbox.flush(mail.Mailer(), FAR())
    assert q_mon("select count(*) from outbox")[0][0] == 0
    assert monitor_row(mid, "alerted_state")[0] is None


def test_expiry_keeps_newer_valid_rows(stack):
    uid = make_identity_user()
    mid = make_monitor(user_id=uid, state="UP", alerted_state="UP")
    for subject, kind in (("DOWN#1", "down"), ("UP#2", "up"), ("DOWN#3", "down"), ("UP#4", "up")):
        add_row(uid, subject, kind, mid)
    q_mon("update outbox set created_at = now() - interval '30 hours' where subject = 'DOWN#1'")
    box = mail.Mailer(keep=True)
    outbox.flush(box, FAR())
    outbox.flush(box, FAR())
    sent = [m["subject"] for m in box.outbox]
    assert "DOWN#1" not in sent and "UP#2" not in sent and sent == ["DOWN#3", "UP#4"]


def test_flush_is_round_robin_by_recipient(stack):
    noisy, honest = make_identity_user("noisy@gmail.com"), make_identity_user("honest@gmail.com")
    for i in range(10):
        add_row(noisy, f"n{i}")
    add_row(honest, "h")
    box = mail.Mailer(keep=True)
    outbox.flush(box, FAR())
    assert [m["to"] for m in box.outbox[:2]] == ["noisy@gmail.com", "honest@gmail.com"]


def test_rows_of_a_deleted_account_are_dropped_not_sent(stack):
    add_row("no-such-user", "orphan")
    box = mail.Mailer(keep=True)
    outbox.flush(box, FAR())
    assert box.outbox == [] and row("orphan")[1] is True


def test_identity_down_leaves_everything_queued(stack):
    from pulsewatch_common import internal

    uid = make_identity_user()
    add_row(uid, "A", "down")
    internal.clear_test_clients()  # identity unreachable
    box = mail.Mailer(keep=True)
    assert outbox.flush(box, FAR()) == 0 and box.outbox == []
    assert row("A") == (0, False, False)


def test_login_link_endpoint_sends_only_our_own_links(stack):
    import json

    from pulsewatch_common.internal import sign_headers

    from conftest import KEYS

    def call(link):
        body = json.dumps({"to": "x@gmail.com", "link": link}, separators=(",", ":")).encode()
        h = sign_headers("identity", KEYS["IDENTITY_NOTIFIER"], "POST", "/internal/notifier/v1/login-link", body)
        return stack.clients["notifier"].post(
            "/internal/notifier/v1/login-link", content=body, headers={**h, "content-type": "application/json"}
        )

    assert call("http://localhost:6173/signin?token=abc").status_code == 200
    assert stack.mail.outbox[-1]["subject"] == "Your PulseWatch sign-in link"
    assert call("https://evil.example/signin?token=abc").status_code == 400
    assert call("http://localhost:6173/other?token=abc").status_code == 400
