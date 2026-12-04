"""Endpoints for other services only. Every call must carry a valid signature for its edge."""

from fastapi import APIRouter, Depends, HTTPException
from pulsewatch_common.clock import now
from pulsewatch_common.internal import internal_auth
from pulsewatch_common.web_security import sha256
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import SessionRow, User

router = APIRouter(prefix="/internal/identity/v1")

from_monitors = internal_auth(lambda: {"monitors": get_settings().EDGE_KEY_IDENTITY_MONITORS})
from_notifier = internal_auth(lambda: {"notifier": get_settings().EDGE_KEY_IDENTITY_NOTIFIER})


class TokenIn(BaseModel):
    token: str


class IdsIn(BaseModel):
    user_ids: list[str]


@router.post("/sessions/verify")
def verify_session(body: TokenIn, _: str = Depends(from_monitors), session: Session = Depends(get_db)):
    row = session.scalar(select(SessionRow).where(SessionRow.token_hash == sha256(body.token), SessionRow.expires_at > now()))
    if not row:
        raise HTTPException(404, "No such session.")
    return {"user_id": row.user_id}


@router.post("/users/emails")
def user_emails(body: IdsIn, _: str = Depends(from_notifier), session: Session = Depends(get_db)):
    ids = body.user_ids[:200]
    rows = session.execute(select(User.id, User.email_norm).where(User.id.in_(ids))).all()
    return {"emails": {r[0]: r[1] for r in rows}}
