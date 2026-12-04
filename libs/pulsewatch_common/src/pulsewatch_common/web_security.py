"""Request-origin protection and standard response headers, shared by the services that face browsers."""

import hashlib
import ipaddress
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def client_ip(req: Request) -> str:
    """Vercel sets x-vercel-forwarded-for / x-real-ip itself (clients cannot spoof them). IPv6 is grouped by /64."""
    raw = (
        req.headers.get("x-vercel-forwarded-for")
        or req.headers.get("x-real-ip")
        or req.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or (req.client.host if req.client else "unknown")
    )
    try:
        ip = ipaddress.ip_address(raw.strip())
        if ip.version == 6:
            return str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address)
        return str(ip)
    except ValueError:
        return raw[:64]


def install_web_security(app: FastAPI, site_origin: str, csrf_exempt_prefixes: tuple[str, ...] = ("/internal/",)) -> None:
    """State-changing browser requests must come from our own origin. Internal service-to-service routes
    (under /internal/) are exempt because they authenticate with a signed request instead."""

    @app.middleware("http")
    async def csrf_and_headers(request: Request, call_next):
        exempt = request.url.path.startswith(csrf_exempt_prefixes)
        if request.method not in ("GET", "HEAD", "OPTIONS") and not exempt:
            origin = request.headers.get("origin") or ""
            if not origin:
                p = urlsplit(request.headers.get("referer") or "")
                origin = f"{p.scheme}://{p.netloc}" if p.netloc else ""
            if origin != site_origin:
                return JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        return resp
