"""RQ worker entrypoint: python -m app.worker  (scale with more containers/processes)."""
import logging

from redis import Redis
from rq import Queue, Worker

from .config import get_settings
from .db import init_db
from .jobs import QUEUE

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

if __name__ == "__main__":
    init_db()
    conn = Redis.from_url(get_settings().redis_url)
    Worker([Queue(QUEUE, connection=conn)], connection=conn).work(with_scheduler=True)
