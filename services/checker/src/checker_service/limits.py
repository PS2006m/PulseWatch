from pulsewatch_common.ratelimit import RateLimiter

from .database import db

limiter = RateLimiter(db)
