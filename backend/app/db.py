"""The Postgres engine, a session per request, and the Redis activity queue.

The engine pools connections, so it is created once per process and every request borrows a
connection from it rather than opening its own.
"""
import logging

import redis
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .config import settings

engine = create_engine(
    settings.DATABASE_URL,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    # A connection the database closed while it sat in the pool is replaced, not handed out.
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_session():
    """FastAPI dependency: one session per request, closed when the request ends."""
    with SessionLocal() as session:
        yield session


redis_client = redis.StrictRedis(
    host=settings.REDIS_HOST, port=settings.REDIS_PORT, db=0
)


def push_to_redis(msg, key=settings.REDIS_KEY):
    """Publish an activity message onto the worker queue.

    The queue is a side channel for activity logging, so an unreachable Redis
    must not fail the request that triggered it.
    """
    try:
        redis_client.lpush(key, str(msg))
    except redis.RedisError:
        logging.getLogger(__name__).warning("could not publish to Redis", exc_info=True)


def read_from_redis(key=settings.REDIS_KEY):
    """Block on the worker queue, logging each message. Runs until interrupted."""
    logger = logging.getLogger(__name__)
    while True:
        message = redis_client.blpop(key)
        logger.info(message)
