from fastapi import FastAPI
from pulsewatch_common.web_security import install_web_security
from sqlalchemy import text

from .config import get_settings
from .database import db
from .routes import auth, internal, me


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="PulseWatch identity", docs_url=None, redoc_url=None, openapi_url=None)
    install_web_security(app, s.site_origin)
    app.include_router(auth.router)
    app.include_router(me.router)
    app.include_router(internal.router)

    @app.get("/health")
    def health():
        with db.scope() as session:
            session.execute(text("select 1"))
        return {"ok": True, "service": "identity"}

    return app


app = create_app()
