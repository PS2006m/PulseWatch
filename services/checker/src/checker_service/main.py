import hmac

from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text

from . import tick
from .config import get_settings
from .database import db


def create_app() -> FastAPI:
    app = FastAPI(title="PulseWatch checker", docs_url=None, redoc_url=None, openapi_url=None)

    @app.api_route("/api/cron/tick", methods=["GET", "POST"])
    async def cron_tick(request: Request):
        """One scheduler tick. Called every minute by the scheduler with the shared secret."""
        secret = get_settings().CRON_SECRET
        given = request.headers.get("authorization", "")
        if not secret or not hmac.compare_digest(given, f"Bearer {secret}"):
            raise HTTPException(401, "Unauthorized.")
        return await tick.run_tick()

    @app.get("/health")
    def health():
        with db.scope() as session:
            session.execute(text("select 1"))
        return {"ok": True, "service": "checker"}

    return app


app = create_app()
