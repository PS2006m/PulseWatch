import threading

import pytest

from conftest import sign_in
from testkit import q_mon


def add(gw, i, url=None):
    return gw.post("/api/monitors", json={"name": f"s{i}", "url": url or f"https://site{i}.example.com/"})


@pytest.fixture
def signed(stack, fake_dns, monkeypatch):
    sign_in(stack)
    return stack.gateway


@pytest.fixture
def no_add_limit(monkeypatch):
    from monitors_service.routes import monitors

    real = monitors.limiter.hit
    monkeypatch.setattr(monitors.limiter, "hit", lambda *a, **k: True)
    return real


def test_limit_20_and_21st_refused(signed, no_add_limit):
    for i in range(20):
        assert add(signed, i).status_code == 201
    r = add(signed, 21)
    assert r.status_code == 400 and "limit of 20" in r.json()["detail"]
    assert signed.get("/api/monitors/usage").json() == {"used": 20, "limit": 20}


def test_cap_holds_under_concurrency(stack, signed, no_add_limit):
    for i in range(15):
        assert add(signed, i).status_code == 201
    results = []

    def go(i):
        gw = stack.new_gateway()
        gw.cookies = dict(signed.cookies)
        results.append(add(gw, 100 + i).status_code)

    ts = [threading.Thread(target=go, args=(i,)) for i in range(10)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count(201) == 5
    assert q_mon("select count(*) from monitors")[0][0] == 20


def test_global_cap(signed):
    from monitors_service import config

    config.set_settings(config.get_settings().model_copy(update={"MAX_TOTAL_MONITORS": 1}))
    assert add(signed, 1).status_code == 201
    r = add(signed, 2)
    assert r.status_code == 503 and "capacity" in r.json()["detail"]


def test_global_cap_counts_other_users_despite_row_level_security(stack, fake_dns):
    from monitors_service import config

    config.set_settings(config.get_settings().model_copy(update={"MAX_TOTAL_MONITORS": 1}))
    a, b = stack.new_gateway(), stack.new_gateway()
    sign_in(stack, a, "a@gmail.com")
    sign_in(stack, b, "b@gmail.com")
    assert add(a, 1).status_code == 201
    assert add(b, 2).status_code == 503  # b cannot SEE a's row, but the cap still applies


def test_duplicate_and_normalised(signed):
    assert add(signed, 1, "https://Example.com:443/a").status_code == 201
    assert add(signed, 2, "HTTPS://example.com/a").status_code == 400


def test_private_refused_at_add_time(signed):
    for url in [
        "http://127.0.0.1/",
        "http://169.254.169.254/latest",
        "http://privatehost.example.com/",
        "http://metahost.example.com/",
        "http://localhost/",
        "ftp://example.com/",
        "https://example.com:8443/",
        "http://user:pw@example.com/",
        "http://[::1]/",
    ]:
        assert add(signed, 1, url).status_code in (400, 429), url


def test_bad_urls_are_400_not_500(signed):
    for url in ["http://[::1", "http://a.com:99999/", "http://u:p@example.org/", "http://exa\\mple.com/"]:
        assert add(signed, 1, url).status_code in (400, 429), url


def test_three_rejections_lock_adding(signed):
    for _ in range(3):
        assert add(signed, 1, "http://127.0.0.1/").status_code == 400
    r = add(signed, 1, "https://fine.example.com/")
    assert r.status_code == 429 and "24 hours" in r.json()["detail"]


def test_unresolvable_host(signed):
    assert add(signed, 1, "https://nxdomain.example.com/").status_code == 400


def test_new_monitor_is_quarantined(signed):
    assert add(signed, 1).json()["state"] == "PENDING_REVIEW"


def test_isolation_between_users(stack, fake_dns):
    a, b = stack.new_gateway(), stack.new_gateway()
    sign_in(stack, a, "a@gmail.com")
    sign_in(stack, b, "b@gmail.com")
    mid = add(a, 1).json()["id"]
    assert b.get("/api/monitors").json()["monitors"] == []
    assert b.delete(f"/api/monitors/{mid}").status_code == 404
    assert b.patch(f"/api/monitors/{mid}", json={"name": "x"}).status_code == 404
    assert b.get(f"/api/monitors/{mid}/history").status_code == 404


def test_requires_login(stack):
    gw = stack.gateway
    assert gw.get("/api/monitors").status_code == 401
    assert gw.post("/api/monitors", json={"name": "a", "url": "https://x.example.com"}).status_code == 401


def test_name_validation_and_rename(signed):
    assert signed.post("/api/monitors", json={"name": " ", "url": "https://a.example.com"}).status_code == 400
    assert signed.post("/api/monitors", json={"name": "x" * 61, "url": "https://a.example.com"}).status_code == 400
    bad = "a" + chr(13) + chr(10) + "Bcc: x"
    assert signed.post("/api/monitors", json={"name": bad, "url": "https://ok.example.com/"}).status_code == 400
    mid = add(signed, 1).json()["id"]
    assert signed.patch(f"/api/monitors/{mid}", json={"name": "New"}).json()["name"] == "New"
    assert signed.patch(f"/api/monitors/{mid}", json={"paused": True}).status_code == 400  # still quarantined


def test_csrf_on_monitors(signed):
    assert (
        signed.post(
            "/api/monitors", json={"name": "x", "url": "https://a.example.com/"}, origin="https://evil.example"
        ).status_code
        == 403
    )


def test_pause_resets_alert_memory_and_closes_incident(signed):
    mid = add(signed, 1).json()["id"]
    q_mon("update monitors set state='DOWN', alerted_state='DOWN' where id=%s", (mid,))
    q_mon("insert into incidents (monitor_id, started_at, cause) values (%s, now(), 'x')", (mid,))
    assert signed.patch(f"/api/monitors/{mid}", json={"paused": True}).status_code == 200
    assert q_mon("select alerted_state, state from monitors where id=%s", (mid,))[0] == (None, "PAUSED")
    assert q_mon("select ended_at is not null from incidents where monitor_id=%s", (mid,))[0][0] is True


def test_health_is_public_and_minimal(stack):
    body = stack.clients["monitors"].get("/api/health").json()
    assert set(body) == {"ok", "database", "last_tick_at", "last_checks_at"} and body["database"] is True


def test_session_revoked_by_logout_is_rejected_after_cache(stack, fake_dns):
    from monitors_service import auth

    sign_in(stack)
    assert stack.gateway.get("/api/monitors").status_code == 200
    stack.gateway.post("/api/auth/logout")
    auth._CACHE.clear()  # the 15 s cache is the only window in which a revoked session may still work
    assert stack.gateway.get("/api/monitors").status_code == 401
