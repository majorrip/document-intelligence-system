"""Background job queue (Redis + RQ). Run workers with: python -m app.worker"""
import logging
from functools import lru_cache

from .config import get_settings

log = logging.getLogger(__name__)
QUEUE = "documents"


@lru_cache
def _queue():
    from redis import Redis
    from rq import Queue

    return Queue(QUEUE, connection=Redis.from_url(get_settings().redis_url))


def enqueue_processing(doc_id: str, extractor: str | None = None) -> str | None:
    s = get_settings()
    if s.sync_processing:
        from .services import process_document

        process_document(doc_id, extractor)
        return None
    from rq import Retry

    job = _queue().enqueue(
        "app.services.process_document", doc_id, extractor,
        job_id=None, job_timeout=s.job_timeout_s, result_ttl=3600, failure_ttl=7 * 24 * 3600,
        retry=Retry(max=s.job_max_retries, interval=[15, 60, 300][: s.job_max_retries]),
        description=f"process {doc_id}",
    )
    return job.id


def queue_stats() -> dict:
    s = get_settings()
    if s.sync_processing:
        return {"mode": "sync"}
    try:
        q = _queue()
        from rq import Worker

        return {"mode": "rq", "queued": q.count, "failed": q.failed_job_registry.count,
                "started": q.started_job_registry.count, "workers": Worker.count(queue=q)}
    except Exception as e:  # Redis down must not break the API
        return {"mode": "rq", "error": str(e)}
