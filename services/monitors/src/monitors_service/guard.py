import os

from pulsewatch_common.netguard import Guard

from .config import get_settings


def make_guard() -> Guard:
    s = get_settings()
    own = {s.site_host}
    for v in (os.environ.get("VERCEL_URL"), os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"), os.environ.get("VERCEL_BRANCH_URL")):
        if v:
            own.add(v.lower())
    return Guard(own_hosts=own)
