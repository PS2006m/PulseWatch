from datetime import timedelta

from pulsewatch_common.ratelimit import RateLimiter

from .database import db

limiter = RateLimiter(db)
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
REJECTION_LOCK_COUNT = 3
