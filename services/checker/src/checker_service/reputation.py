"""Reputation providers (spec section 6A). Each returns 'clean', 'bad', 'error' or 'skip'.
They send only the URL, never anything about the user. 'clean' only means 'not known to be bad'."""

from __future__ import annotations

import base64
from datetime import timedelta
from urllib.parse import urlsplit

import httpx

from .config import get_settings
from .limits import limiter as ratelimit

_SLD = {"co", "com", "org", "net", "gov", "ac", "edu", "or", "ne"}


def registrable_domain(host: str) -> str:
    """Approximation of the registrable domain (no public-suffix list bundled)."""
    parts = host.lower().strip(".").split(".")
    if len(parts) <= 2:
        return ".".join(parts)
    if len(parts[-1]) == 2 and parts[-2] in _SLD:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


class SafeBrowsing:
    name = "safebrowsing"

    async def check(self, url: str) -> str:
        key = get_settings().SAFE_BROWSING_API_KEY
        if not key:
            return "error"  # required provider: fail closed when not configured
        host = urlsplit(url).hostname or ""
        entries = [{"url": url}, {"url": f"http://{registrable_domain(host)}/"}]
        body = {
            "client": {"clientId": "pulsewatch", "clientVersion": "1.0"},
            "threatInfo": {
                "threatTypes": ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE", "POTENTIALLY_HARMFUL_APPLICATION"],
                "platformTypes": ["ANY_PLATFORM"],
                "threatEntryTypes": ["URL"],
                "threatEntries": entries,
            },
        }
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                r = await c.post("https://safebrowsing.googleapis.com/v4/threatMatches:find", params={"key": key}, json=body)
            if r.status_code != 200:
                return "error"
            return "bad" if r.json().get("matches") else "clean"
        except (httpx.HTTPError, ValueError):
            return "error"


class URLhaus:
    name = "urlhaus"

    async def check(self, url: str) -> str:
        key = get_settings().URLHAUS_AUTH_KEY
        if not key:
            return "skip"
        host = urlsplit(url).hostname or ""
        try:
            async with httpx.AsyncClient(timeout=8, headers={"Auth-Key": key}) as c:
                r = await c.post("https://urlhaus-api.abuse.ch/v1/url/", data={"url": url})
                if r.status_code != 200:
                    return "error"
                st = r.json().get("query_status")
                if st == "ok":
                    return "bad"
                if st != "no_results":
                    return "error"
                r = await c.post("https://urlhaus-api.abuse.ch/v1/host/", data={"host": host})
                if r.status_code != 200:
                    return "error"
                j = r.json()
                if j.get("query_status") == "ok" and int(j.get("urls_online") or 0) > 0:
                    return "bad"
                return "clean" if j.get("query_status") in ("ok", "no_results") else "error"
        except (httpx.HTTPError, ValueError):
            return "error"


class VirusTotal:
    name = "virustotal"

    async def check(self, url: str) -> str:
        key = get_settings().VIRUSTOTAL_API_KEY
        if not key:
            return "skip"
        import asyncio

        ok = await asyncio.to_thread(
            lambda: ratelimit.hit("vt", 4, timedelta(minutes=1)) and ratelimit.hit("vt-day", 450, timedelta(days=1))
        )
        if not ok:
            return "skip"  # free-tier budget: look up an existing verdict only, sparingly
        uid = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                r = await c.get(f"https://www.virustotal.com/api/v3/urls/{uid}", headers={"x-apikey": key})
            if r.status_code == 404:
                return "clean"
            if r.status_code != 200:
                return "error"
            stats = r.json()["data"]["attributes"]["last_analysis_stats"]
            return "bad" if int(stats.get("malicious", 0)) >= 2 else "clean"
        except (httpx.HTTPError, ValueError, KeyError):
            return "error"


class DevStub:
    """Local development only (refused unless SITE_URL is localhost)."""

    name = "devstub"

    async def check(self, url: str) -> str:
        return "bad" if "malware-test" in url else "clean"


def default_providers() -> list:
    if get_settings().REPUTATION_DEV_STUB:
        return [DevStub()]
    return [SafeBrowsing(), URLhaus(), VirusTotal()]


async def assess(providers, url: str) -> str:
    """'bad' if any says bad; 'error' if any errors (fail closed); else 'clean'."""
    import asyncio

    results = await asyncio.gather(*(p.check(url) for p in providers), return_exceptions=True)
    results = [x if isinstance(x, str) else "error" for x in results]
    if "bad" in results:
        return "bad"
    if "error" in results:
        return "error"
    return "clean"
