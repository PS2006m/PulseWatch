"""Service-to-service requests must carry a valid signature for their edge."""

import json
import time

from pulsewatch_common.internal import H_CALLER, H_SIG, H_TS, sign_headers

from conftest import KEYS

VERIFY = "/internal/identity/v1/sessions/verify"
FLUSH = "/internal/notifier/v1/flush"
PURGE = "/internal/monitors/v1/users/someone"


def call(stack, service, method, path, caller, key, body=None, tamper=None, ts_shift=0):
    raw = json.dumps(body, separators=(",", ":")).encode() if body is not None else b""
    headers = sign_headers(caller, key, method, path, raw)
    if ts_shift:  # re-sign with a stale timestamp
        import hashlib
        import hmac

        ts = str(int(time.time()) + ts_shift)
        canon = f"{method}\n{path}\n{ts}\n{hashlib.sha256(raw).hexdigest()}".encode()
        headers = {H_CALLER: caller, H_TS: ts, H_SIG: hmac.new(key.encode(), canon, hashlib.sha256).hexdigest()}
    if body is not None:
        headers["content-type"] = "application/json"
    if tamper:
        raw = tamper
    return stack.clients[service].request(method, path, content=raw or None, headers=headers)


def test_valid_signature_is_accepted(stack):
    r = call(stack, "identity", "POST", VERIFY, "monitors", KEYS["IDENTITY_MONITORS"], {"token": "nope"})
    assert r.status_code == 404  # authenticated; just no such session


def test_unsigned_requests_are_refused(stack):
    for service, method, path in (("identity", "POST", VERIFY), ("notifier", "POST", FLUSH), ("monitors", "DELETE", PURGE)):
        assert stack.clients[service].request(method, path, json={}).status_code == 401


def test_wrong_key_stale_timestamp_and_tampered_body_are_refused(stack):
    body = {"token": "x"}
    assert call(stack, "identity", "POST", VERIFY, "monitors", "wrong-key", body).status_code == 401
    assert call(stack, "identity", "POST", VERIFY, "monitors", KEYS["IDENTITY_MONITORS"], body, ts_shift=-120).status_code == 401
    assert call(stack, "identity", "POST", VERIFY, "monitors", KEYS["IDENTITY_MONITORS"], body, ts_shift=120).status_code == 401
    assert (
        call(stack, "identity", "POST", VERIFY, "monitors", KEYS["IDENTITY_MONITORS"], body, tamper=b'{"token":"y"}').status_code
        == 401
    )


def test_a_service_cannot_use_another_edges_key_or_endpoint(stack):
    # the checker only shares a key with the notifier: it cannot call identity or monitors at all
    assert call(stack, "identity", "POST", VERIFY, "checker", KEYS["CHECKER_NOTIFIER"], {"token": "x"}).status_code == 401
    assert call(stack, "monitors", "DELETE", PURGE, "checker", KEYS["CHECKER_NOTIFIER"]).status_code == 401
    # identity cannot trigger the notifier's flush (only the checker may)
    assert call(stack, "notifier", "POST", FLUSH, "identity", KEYS["IDENTITY_NOTIFIER"], {"budget_seconds": 5}).status_code == 401
    # the notifier may not verify sessions (only monitors may)
    assert call(stack, "identity", "POST", VERIFY, "notifier", KEYS["IDENTITY_NOTIFIER"], {"token": "x"}).status_code == 401


def test_internal_routes_do_not_accept_browser_cookies_or_origin_alone(stack):
    r = stack.clients["monitors"].request(
        "DELETE", PURGE, headers={"Origin": "http://localhost:6173"}, cookies={"pw_session": "x"}
    )
    assert r.status_code == 401
