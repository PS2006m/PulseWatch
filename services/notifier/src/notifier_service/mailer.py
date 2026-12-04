"""Delivery through Resend (HTTPS API). With no API key, mail is printed to the console (development only)."""

import logging
import threading
import time

import httpx

from .config import get_settings

log = logging.getLogger("notifier.mail")


class Mailer:
    @property
    def last_error(self):
        return getattr(self._tl, "v", None)

    @last_error.setter
    def last_error(self, value):
        self._tl.v = value

    """Replaceable in tests: collects messages in `outbox`."""

    def __init__(self, keep: bool = False):
        self.keep = keep  # tests keep a copy of every message; production does not
        self._tl = threading.local()  # per-thread so concurrent sends cannot overwrite each other's result
        self.min_interval = 0.5 if get_settings().RESEND_API_KEY else 0.0  # Resend allows ~2 requests/s
        self.outbox: list[dict] = []

    def send(self, to: str, subject: str, text: str, attempts: int = 3, timeout: float = 10, idem: str | None = None) -> bool:
        s = get_settings()
        msg = {"to": to, "subject": subject, "text": text}
        self.last_error = None
        if self.keep:
            self.outbox.append(msg)
        if not s.RESEND_API_KEY:
            print(f"\n--- DEV EMAIL to {to} ---\nSubject: {subject}\n{text}\n--- end ---\n", flush=True)
            return True
        for attempt in range(attempts):
            try:
                tmo = httpx.Timeout(connect=2, read=3, write=2, pool=1) if timeout <= 5 else httpx.Timeout(timeout)
                headers = {"Authorization": f"Bearer {s.RESEND_API_KEY}"}
                if idem:
                    headers["Idempotency-Key"] = idem  # a retried send is never delivered twice
                r = httpx.post(
                    "https://api.resend.com/emails",
                    timeout=tmo,
                    headers=headers,
                    json={"from": f"PulseWatch <{s.MAIL_FROM}>", "to": [to], "subject": subject, "text": text},
                )
                if r.status_code < 300:
                    return True
                log.error("Resend error status=%s body=%s", r.status_code, r.text[:200])
                if r.status_code == 429:
                    self.last_error = "rate_limited"
                    return False
                if r.status_code in (400, 422):
                    self.last_error = "permanent"  # bad recipient/payload: retrying will never help
                    return False
                # 401/403 (key revoked, domain not verified) and everything else: transient, retried with back-off.
                # The alert must survive until the owner fixes the configuration.
            except httpx.HTTPError as e:
                log.error("Resend request failed: %s", type(e).__name__)
            if attempt < attempts - 1:
                time.sleep(1.5 * (attempt + 1))
        return False


_mailer: Mailer | None = None


def get_mailer() -> Mailer:
    global _mailer
    if _mailer is None:
        _mailer = Mailer()
    return _mailer


def set_mailer(m: Mailer) -> None:
    global _mailer
    _mailer = m


def login_message(link: str):
    return (
        "Your PulseWatch sign-in link",
        f"Use this link to sign in to PulseWatch. It works once and expires in 15 minutes.\n\n{link}\n\n"
        "If you did not ask for this, ignore this email.",
    )
