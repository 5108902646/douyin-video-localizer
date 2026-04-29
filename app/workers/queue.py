from redis import Redis
from rq import Queue

from app.config import get_settings


QUEUE_NAME = "video-localizer"


def get_redis_connection() -> Redis:
    settings = get_settings()
    return Redis.from_url(settings.redis_url)


def get_queue() -> Queue:
    return Queue(QUEUE_NAME, connection=get_redis_connection())

