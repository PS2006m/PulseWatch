"""Endpoints for other services only (signed requests)."""

import asyncio
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pulsewatch_common.internal import internal_auth
from pydantic import BaseModel

from .. import mailer as mail
from .. import outbox
from ..config import get_settings

router = APIRouter(prefix="/internal/notifier/v1")
from_checker = internal_auth(lambda: {"checker": get_settings().EDGE_KEY_CHECKER_NOTIFIER})
from_identity = internal_auth(lambda: {"identity": get_settings().EDGE_KEY_IDENTITY_NOTIFIER})


class FlushIn(BaseModel):
    budget_seconds: int = 30


class LoginLinkIn(BaseModel):
    to: str
    link: str


@router.post("/flush")
async def flush(body: FlushIn, _: str = Depends(from_checker)):
    deadline = time.monotonic() + max(3, min(body.budget_seconds, 45)) - 8  # leave room for one send
    sent = await asyncio.to_thread(outbox.flush, mail.get_mailer(), deadline)
    return {"sent": sent}


@router.post("/login-link")
async def login_link(body: LoginLinkIn, _: str = Depends(from_identity)):
    """Send a sign-in link. The notifier builds the message itself and only accepts a link that points at our own
    site, so a compromised caller cannot use it to send arbitrary content."""
    s = get_settings()
    p = urlsplit(body.link)
    if f"{p.scheme}://{p.netloc}" != s.site_origin or p.path != "/signin":
        raise HTTPException(400, "Refused.")
    subject, text = mail.login_message(body.link)
    ok = await asyncio.to_thread(mail.get_mailer().send, body.to, subject, text, 2, 5)
    if not ok:
        raise HTTPException(502, "Could not send.")
    return {"ok": True}
