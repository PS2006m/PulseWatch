"""Signed service-to-service requests.

Every call between services carries an HMAC over method, path, timestamp and body hash, using a key that is
shared by exactly two services (one key per edge). A service only holds the keys of its own edges, so a
compromised service can impersonate nobody else. Replays older than 60 seconds are refused."""

import hashlib
import hmac
import json
import time
from collections.abc import Callable

import httpx
from fastapi import HTTPException, Request

H_CALLER, H_TS, H_SIG = "x-pw-caller", "x-pw-timestamp", "x-pw-signature"
MAX_SKEW = 60


def _canonical(method: str, path: str, ts: str, body: bytes) -> bytes:
    return f"{method.upper()}\n{path}\n{ts}\n{hashlib.sha256(body).hexdigest()}".encode()


def sign_headers(caller: str, key: str, method: str, path: str, body: bytes = b"") -> dict[str, str]:
    ts = str(int(time.time()))
    sig = hmac.new(key.encode(), _canonical(method, path, ts, body), hashlib.sha256).hexdigest()
    return {H_CALLER: caller, H_TS: ts, H_SIG: sig}


def internal_auth(keys: Callable[[], dict[str, str]]):
    """FastAPI dependency. `keys()` maps each allowed caller name to the key of its edge with this service.
    Returns the verified caller's name."""

    async def dependency(request: Request) -> str:
        caller = request.headers.get(H_CALLER, "")
        ts = request.headers.get(H_TS, "")
        sig = request.headers.get(H_SIG, "")
        key = keys().get(caller)
        if not key or not ts.isdigit() or abs(time.time() - int(ts)) > MAX_SKEW:
            raise HTTPException(401, "Unauthorized.")
        body = await request.body()
        expected = hmac.new(key.encode(), _canonical(request.method, request.url.path, ts, body), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            raise HTTPException(401, "Unauthorized.")
        return caller

    return dependency


# Tests register an in-process client per base URL instead of making real network calls.
_test_clients: dict[str, httpx.Client] = {}


def register_test_client(base_url: str, client: httpx.Client) -> None:
    _test_clients[base_url.rstrip("/")] = client


def clear_test_clients() -> None:
    _test_clients.clear()


class ServiceClient:
    """A signing HTTP client for one peer service."""

    def __init__(self, name: str, caller: str, base_url: str, key: str, timeout: float = 4.0):
        self.name, self.caller, self.base_url, self.key, self.timeout = name, caller, base_url.rstrip("/"), key, timeout

    def request(self, method: str, path: str, json_body: dict | None = None) -> httpx.Response:
        body = json.dumps(json_body, separators=(",", ":")).encode() if json_body is not None else b""
        headers = sign_headers(self.caller, self.key, method, path, body)
        if body:
            headers["content-type"] = "application/json"
        client = _test_clients.get(self.base_url)
        if client is not None:
            return client.request(method, path, content=body or None, headers=headers)
        with httpx.Client(base_url=self.base_url, timeout=self.timeout, trust_env=False) as c:
            return c.request(method, path, content=body or None, headers=headers)
