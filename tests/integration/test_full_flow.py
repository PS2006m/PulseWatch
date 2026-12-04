"""The whole product across all services: browser -> gateway -> identity/monitors -> checker -> notifier."""

import asyncio

from checker_service import tick
from checker_service.reputation import DevStub
from pulsewatch_common.netguard import FetchResult, Guard

from conftest import sign_in
from testkit import q_id, q_mon


async def run_tick(fetcher):
    return await tick.run_tick(guard=Guard(), providers=[DevStub()], fetcher=fetcher)


async def test_sign_in_add_site_down_email_and_recovery(stack, fake_dns):
    sign_in(stack, email="owner@gmail.com")
    r = stack.gateway.post("/api/monitors", json={"name": "Docs", "url": "https://docs.example.com/"})
    assert r.status_code == 201 and r.json()["state"] == "PENDING_REVIEW"
    state = {"ok": True}

    async def fetcher(url):
        return FetchResult(state["ok"], 200 if state["ok"] else 503, 12, None if state["ok"] else "status")

    await run_tick(fetcher)  # vet: quarantine -> UNKNOWN (then first check)
    await asyncio.sleep(2.2)
    await run_tick(fetcher)
    site = stack.gateway.get("/api/monitors").json()["monitors"][0]
    assert site["state"] == "UP" and site["last_latency_ms"] == 12
    state["ok"] = False
    await asyncio.sleep(2.2)
    await run_tick(fetcher)
    assert [m["subject"] for m in stack.mail.outbox if m["subject"].startswith("DOWN")] == ["DOWN: Docs"]
    assert stack.mail.outbox[-1]["to"] == "owner@gmail.com"
    state["ok"] = True
    await asyncio.sleep(2.2)
    await run_tick(fetcher)
    assert [m["subject"] for m in stack.mail.outbox][-1] == "Recovered: Docs"
    assert stack.gateway.get("/api/monitors").json()["monitors"][0]["state"] == "UP"


def test_account_deletion_purges_everything_and_only_that_user(stack, fake_dns):
    a, b = stack.new_gateway(), stack.new_gateway()
    sign_in(stack, a, "a@gmail.com")
    sign_in(stack, b, "b@gmail.com")
    a_id = q_id("select id from users where email_norm='a@gmail.com'")[0][0]
    for i in range(2):
        assert a.post("/api/monitors", json={"name": f"a{i}", "url": f"https://a{i}.example.com/"}).status_code == 201
    assert b.post("/api/monitors", json={"name": "b", "url": "https://b.example.com/"}).status_code == 201
    q_mon(
        "insert into outbox (user_id, subject, body, kind, created_at, attempts, next_attempt_at) values (%s,'x','y','other',now(),0,now())",
        (a_id,),
    )
    assert a.delete("/api/me").status_code == 200
    assert q_id("select count(*) from users where email_norm='a@gmail.com'")[0][0] == 0
    assert q_mon("select count(*) from monitors where user_id=%s", (a_id,))[0][0] == 0
    assert q_mon("select count(*) from outbox where user_id=%s", (a_id,))[0][0] == 0
    assert q_mon("select count(*) from rate_events where key like %s", (f"%:{a_id}",))[0][0] == 0
    assert len(b.get("/api/monitors").json()["monitors"]) == 1  # the other user is untouched
    assert a.get("/api/me").status_code == 401


def test_account_deletion_deletes_nothing_when_monitors_is_unreachable(stack, fake_dns):
    from pulsewatch_common import internal

    sign_in(stack, email="keep@gmail.com")
    stack.gateway.post("/api/monitors", json={"name": "x", "url": "https://x.example.com/"})
    internal.clear_test_clients()
    assert stack.gateway.delete("/api/me").status_code == 502
    assert q_id("select count(*) from users")[0][0] == 1 and q_mon("select count(*) from monitors")[0][0] == 1


def test_signed_out_session_stops_working_everywhere(stack, fake_dns):
    from monitors_service import auth

    sign_in(stack)
    assert stack.gateway.get("/api/monitors").status_code == 200
    stack.gateway.post("/api/auth/logout")
    auth._CACHE.clear()
    assert stack.gateway.get("/api/monitors").status_code == 401
