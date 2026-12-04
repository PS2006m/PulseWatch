import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import delete
from sqlalchemy.orm import Session

from .. import clients
from ..database import get_db
from ..models import LoginToken, User
from ..security import COOKIE, current_user

log = logging.getLogger("identity")
router = APIRouter(prefix="/api/me")


@router.get("")
def me(user: User = Depends(current_user)):
    return {"email": user.email_norm}


@router.delete("")
def delete_me(response: Response, user: User = Depends(current_user), session: Session = Depends(get_db)):
    """Delete the account. The monitors service purges the user's sites first; if that fails nothing is deleted,
    so the user can simply try again."""
    try:
        r = clients.monitors().request("DELETE", f"/internal/monitors/v1/users/{user.id}")
        ok = r.status_code < 300
    except Exception:
        log.exception("monitors unreachable")
        ok = False
    if not ok:
        raise HTTPException(502, "Could not delete your data right now. Please try again in a minute.")
    session.execute(delete(LoginToken).where(LoginToken.email_norm == user.email_norm))
    session.delete(user)  # sessions go with it (ON DELETE CASCADE)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}
