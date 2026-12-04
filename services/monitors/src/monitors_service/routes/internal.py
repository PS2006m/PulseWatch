"""Endpoints for other services only (signed requests)."""

from fastapi import APIRouter, Depends
from pulsewatch_common.internal import internal_auth
from sqlalchemy import text

from ..config import get_settings
from ..database import db

router = APIRouter(prefix="/internal/monitors/v1")
from_identity = internal_auth(lambda: {"identity": get_settings().EDGE_KEY_IDENTITY_MONITORS})


@router.delete("/users/{user_id}")
def purge_user(user_id: str, _: str = Depends(from_identity)):
    """Erase everything held for a deleted account: sites (their checks, incidents and rollups cascade),
    queued alerts and rate-limit counters."""
    with db.scope(rls_user=user_id) as s:
        s.execute(text("delete from outbox where user_id = :u"), {"u": user_id})
        s.execute(text("delete from monitors where user_id = :u"), {"u": user_id})
        s.execute(text("delete from rate_events where key like :p"), {"p": f"%:{user_id}"})
    return {"ok": True}
