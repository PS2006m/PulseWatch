import logging
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pulsewatch_common.clock import new_id, now
from pulsewatch_common.gmail import NotGmail, normalise_gmail
from pulsewatch_common.web_security import client_ip, sha256
from pydantic import BaseModel
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from .. import clients
from ..config import get_settings
from ..database import db, get_db
from ..models import SessionRow
from ..security import COOKIE, DAY, HOUR, limiter

log = logging.getLogger("identity")
router = APIRouter(prefix="/api/auth")
GENERIC = {"message": "If that address can receive mail, a sign-in link is on its way."}


class EmailIn(BaseModel):
    email: str


class TokenIn(BaseModel):
    token: str


@router.post("/request")
def request_link(body: EmailIn, request: Request):
    s = get_settings()
    try:
        email = normalise_gmail(body.email)
    except NotGmail as e:
        raise HTTPException(400, str(e)) from None
    ip = client_ip(request)
    if not limiter.hit(f"ip:{ip}", 10, HOUR) or not limiter.hit(f"ipday:{ip}", 30, DAY):
        raise HTTPException(429, "Too many requests. Try again later.")
    if not limiter.hit(f"login:{email}", 3, HOUR):
        return GENERIC  # silently: reveals nothing about the address
    if not limiter.hit("login-global", s.LOGIN_EMAILS_PER_DAY, DAY):
        raise HTTPException(429, "Sign-in is busy right now. Try again later.")
    token = secrets.token_urlsafe(32)
    with db.scope() as session:
        session.execute(
            text(
                "insert into login_tokens (id, email_norm, token_hash, created_at, expires_at) "
                "values (:i, :e, :h, now(), now() + interval '15 minutes')"
            ),
            {"i": new_id(), "e": email, "h": sha256(token)},
        )
    link = f"{s.SITE_URL.rstrip('/')}/signin?token={token}"
    try:
        r = clients.notifier().request("POST", "/internal/notifier/v1/login-link", {"to": email, "link": link})
        if r.status_code >= 300:
            log.error("notifier refused login link: %s", r.status_code)
    except Exception:
        log.exception("notifier unreachable")  # the answer stays generic either way
    return GENERIC


@router.post("/verify")
def verify(body: TokenIn, response: Response, session: Session = Depends(get_db)):
    s = get_settings()
    # single use: the UPDATE matches at most once
    row = session.execute(
        text(
            "update login_tokens set used_at = now() where token_hash = :h and used_at is null "
            "and expires_at > now() returning email_norm"
        ),
        {"h": sha256(body.token)},
    ).first()
    if not row:
        raise HTTPException(400, "This sign-in link is invalid, expired or already used.")
    email = row[0]
    session.execute(
        text("insert into users (id, email_norm, created_at) values (:i, :e, now()) on conflict (email_norm) do nothing"),
        {"i": new_id(), "e": email},
    )
    user_id = session.execute(
        text("update users set last_login_at = now() where email_norm = :e returning id"), {"e": email}
    ).scalar()
    raw = secrets.token_urlsafe(32)
    session.add(SessionRow(user_id=user_id, token_hash=sha256(raw), expires_at=now() + timedelta(days=30)))
    response.set_cookie(COOKIE, raw, max_age=30 * 86400, httponly=True, secure=s.COOKIE_SECURE, samesite="lax", path="/")
    return {"email": email}


@router.post("/logout")
def logout(request: Request, response: Response, session: Session = Depends(get_db)):
    raw = request.cookies.get(COOKIE)
    if raw:
        session.execute(delete(SessionRow).where(SessionRow.token_hash == sha256(raw)))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}
