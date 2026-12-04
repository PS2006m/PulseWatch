from fastapi import FastAPI
from sqlalchemy import text

from .database import db
from .routes import internal


def create_app() -> FastAPI:
    app = FastAPI(title="PulseWatch notifier", docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(internal.router)

    @app.get("/health")
    def health():
        with db.scope() as session:
            session.execute(text("select 1"))
        return {"ok": True, "service": "notifier"}

    return app


app = create_app()
