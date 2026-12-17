"""RQ worker entrypoint: python -m app.worker  (scale with more containers/processes)."""
import logging

from redis import Redis
from rq import Queue, Worker

from .config import get_settings
from .db import init_db
from .embeddings import get_embedder
from .jobs import QUEUE
from . import services  # noqa: F401  preload heavy imports (OCR, PDF, pandas) once, before forking job horses

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

if __name__ == "__main__":
    init_db()
    get_embedder()
    conn = Redis.from_url(get_settings().redis_url)
    Worker([Queue(QUEUE, connection=conn)], connection=conn).work(with_scheduler=True)
