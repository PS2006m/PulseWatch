from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from pulsewatch_common.clock import now
from pulsewatch_common.ratelimit import RateLimiter
from pulsewatch_common.web_security import sha256
from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import db, get_db
from .models import SessionRow, User

COOKIE = "pw_session"
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
limiter = RateLimiter(db)


def current_user(request: Request, session: Session = Depends(get_db)) -> User:
    raw = request.cookies.get(COOKIE)
    if raw:
        row = session.scalar(select(SessionRow).where(SessionRow.token_hash == sha256(raw), SessionRow.expires_at > now()))
        if row:
            user = session.get(User, row.user_id)
            if user:
                return user
    raise HTTPException(401, "Please sign in.")
