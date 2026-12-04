"""Gmail-only identity (spec section 3)."""

import re

_LOCAL_OK = re.compile(r"[a-z0-9.+]+")
GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}


class NotGmail(ValueError):
    pass


def normalise_gmail(raw: str) -> str:
    """Return the canonical address, or raise NotGmail.

    lowercase; googlemail.com -> gmail.com; dots removed from the local part; everything from '+' dropped.
    """
    if not isinstance(raw, str):
        raise NotGmail("Enter a Gmail address.")
    s = raw.strip().lower()
    if len(s) > 254 or s.count("@") != 1:
        raise NotGmail("Enter a valid Gmail address.")
    local, domain = s.split("@")
    if domain not in GMAIL_DOMAINS:
        raise NotGmail("Only Gmail addresses (@gmail.com) are accepted.")
    if not local or not _LOCAL_OK.fullmatch(local) or local.startswith("+"):
        raise NotGmail("Enter a valid Gmail address.")
    local = local.split("+", 1)[0].replace(".", "")
    if not local:
        raise NotGmail("Enter a valid Gmail address.")
    return f"{local}@gmail.com"
