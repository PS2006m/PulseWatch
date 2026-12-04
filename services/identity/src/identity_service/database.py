from pulsewatch_common.db import Database

from .config import get_settings

db = Database(lambda: get_settings().sqlalchemy_url)


def get_db():
    s = db.session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
