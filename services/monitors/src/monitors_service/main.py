from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pulsewatch_common.web_security import install_web_security
from sqlalchemy import text

from .config import get_settings
from .database import db
from .routes import internal, monitors


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="PulseWatch monitors", docs_url=None, redoc_url=None, openapi_url=None)
    install_web_security(app, s.site_origin)
    app.include_router(monitors.router)
    app.include_router(internal.router)

    @app.get("/api/health")
    def health():
        """Public: only whether the database answers and when the scheduler last ran. No secrets."""
        try:
            with db.scope() as session:
                row = session.execute(text("select last_tick_at, last_checks_at from scheduler_state where id = 1")).first()
            return {
                "ok": True,
                "database": True,
                "last_tick_at": row[0] if row else None,
                "last_checks_at": row[1] if row else None,
            }
        except Exception:
            return JSONResponse({"ok": False, "database": False, "last_tick_at": None}, status_code=503)

    return app


app = create_app()
