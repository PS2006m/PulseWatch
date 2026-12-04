from pulsewatch_common.db import Database

from .config import get_settings

db = Database(lambda: get_settings().sqlalchemy_url)
