from conftest import sign_in
from testkit import q_id


def test_non_gmail_refused(stack):
    r = stack.gateway.post("/api/auth/request", json={"email": "a@outlook.com"})
    assert r.status_code == 400 and "Gmail" in r.json()["detail"]


def test_generic_response_and_flow(stack):
    gw = stack.gateway
    r = gw.post("/api/auth/request", json={"email": "New.User+tag@gmail.com"})
    assert r.json()["message"].startswith("If that address can receive mail")
    assert stack.mail.outbox[0]["to"] == "newuser@gmail.com"
    token = stack.mail.outbox[0]["text"].split("token=")[1].split()[0]
    assert gw.get("/api/me").status_code == 401
    assert gw.get("/api/auth/verify").status_code in (404, 405)  # a plain GET never consumes the token
    r = gw.post("/api/auth/verify", json={"token": token})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "max-age=2592000" in cookie
    assert gw.get("/api/me").json() == {"email": "newuser@gmail.com"}
    other = stack.new_gateway()  # single use
    assert other.post("/api/auth/verify", json={"token": token}).status_code == 400


def test_variants_are_one_account(stack):
    sign_in(stack, email="p.ratham+a@gmail.com")
    first = stack.gateway.get("/api/me").json()["email"]
    gw2 = stack.new_gateway()
    sign_in(stack, gw2, "pratham@googlemail.com")
    assert gw2.get("/api/me").json()["email"] == first
    assert q_id("select count(*) from users")[0][0] == 1


def test_token_expiry(stack):
    stack.gateway.post("/api/auth/request", json={"email": "e@gmail.com"})
    token = stack.mail.outbox[-1]["text"].split("token=")[1].split()[0]
    q_id("update login_tokens set expires_at = now() - interval '1 minute'")
    assert stack.gateway.post("/api/auth/verify", json={"token": token}).status_code == 400


def test_tokens_stored_hashed(stack):
    stack.gateway.post("/api/auth/request", json={"email": "h@gmail.com"})
    token = stack.mail.outbox[-1]["text"].split("token=")[1].split()[0]
    stored = q_id("select token_hash from login_tokens")[0][0]
    assert stored != token and len(stored) == 64


def test_rate_limit_per_address(stack):
    for _ in range(5):
        assert stack.gateway.post("/api/auth/request", json={"email": "r@gmail.com"}).status_code == 200
    assert len(stack.mail.outbox) == 3


def test_rate_limit_per_ip(stack):
    codes = [stack.gateway.post("/api/auth/request", json={"email": f"u{i}@gmail.com"}).status_code for i in range(12)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_global_daily_cap(stack):
    from identity_service import config

    config.set_settings(config.get_settings().model_copy(update={"LOGIN_EMAILS_PER_DAY": 2}))
    codes = [stack.gateway.post("/api/auth/request", json={"email": f"g{i}@gmail.com"}).status_code for i in range(4)]
    assert codes == [200, 200, 429, 429] and len(stack.mail.outbox) == 2


def test_csrf_origin_check(stack):
    sign_in(stack)
    gw = stack.gateway
    assert gw.post("/api/auth/logout", origin="https://evil.com").status_code == 403
    assert gw.post("/api/auth/logout", origin="").status_code == 403
    assert gw.post("/api/auth/logout").status_code == 200
    assert gw.get("/api/me").status_code == 401


def test_xff_spoof_ignored_when_vercel_header_present(stack):
    codes = [
        stack.gateway.post(
            "/api/auth/request",
            json={"email": f"u{i}@gmail.com"},
            headers={"x-vercel-forwarded-for": "1.2.3.4", "x-forwarded-for": f"9.9.9.{i}"},
        ).status_code
        for i in range(12)
    ]
    assert codes[10] == 429


def test_ipv6_grouped_by_64(stack):
    codes = [
        stack.gateway.post(
            "/api/auth/request", json={"email": f"w{i}@gmail.com"}, headers={"x-vercel-forwarded-for": f"2001:db8:1:2::{i + 1}"}
        ).status_code
        for i in range(12)
    ]
    assert codes[10] == 429


def test_unreachable_notifier_still_gives_generic_answer(stack, monkeypatch):
    from pulsewatch_common import internal

    internal.clear_test_clients()  # nothing registered: real network attempt to a non-existent host fails
    r = stack.gateway.post("/api/auth/request", json={"email": "z@gmail.com"})
    assert r.status_code == 200 and r.json()["message"].startswith("If that address")


def test_two_simultaneous_first_sign_ins_for_one_address(stack):
    """Both succeed (ON CONFLICT DO NOTHING), no 500 from a unique violation."""
    import threading

    stack.gateway.post("/api/auth/request", json={"email": "race@gmail.com"})
    stack.gateway.post("/api/auth/request", json={"email": "race@gmail.com"})
    tokens = [m["text"].split("token=")[1].split()[0] for m in stack.mail.outbox]
    results = []

    def go(t):
        results.append(stack.new_gateway().post("/api/auth/verify", json={"token": t}).status_code)

    ts = [threading.Thread(target=go, args=(t,)) for t in tokens]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results == [200, 200] or sorted(results) == [200, 200]
    assert q_id("select count(*) from users")[0][0] == 1
