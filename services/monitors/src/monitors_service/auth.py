"""Who is calling? The session cookie is verified by the identity service (signed call). The session id never
touches this service's database; only the resulting user id is used, and it is pinned into the transaction
so Postgres row-level security restricts every query to that user."""

import logging
import time
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from pulsewatch_common.internal import ServiceClient

from .config import get_settings
from .database import db

log = logging.getLogger("monitors")
COOKIE = "pw_session"
_CACHE: dict[str, tuple[float, str]] = {}  # token -> (expires, user_id); 15 s, bounds revocation delay
CACHE_SECONDS = 15


def identity() -> ServiceClient:
    s = get_settings()
    return ServiceClient("identity", "monitors", s.internal_base, s.EDGE_KEY_IDENTITY_MONITORS)


@dataclass
class Principal:
    user_id: str


def current_user(request: Request) -> Principal:
    raw = request.cookies.get(COOKIE)
    if not raw:
        raise HTTPException(401, "Please sign in.")
    hit = _CACHE.get(raw)
    if hit and hit[0] > time.monotonic():
        return Principal(hit[1])
    try:
        r = identity().request("POST", "/internal/identity/v1/sessions/verify", {"token": raw})
    except Exception:
        log.exception("identity unreachable")
        raise HTTPException(503, "Sign-in service is unavailable. Please try again.") from None
    if r.status_code == 404:
        raise HTTPException(401, "Please sign in.")
    if r.status_code >= 300:
        raise HTTPException(503, "Sign-in service is unavailable. Please try again.")
    uid = r.json()["user_id"]
    if len(_CACHE) > 1000:
        _CACHE.clear()
    _CACHE[raw] = (time.monotonic() + CACHE_SECONDS, uid)
    return Principal(uid)


def get_db(user: Principal = Depends(current_user)):
    session = db.session(rls_user=user.user_id)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
