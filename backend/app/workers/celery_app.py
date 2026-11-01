"""Celery application. Redis is the broker; job state lives in Postgres, so no result backend is needed.

    celery -A app.workers.celery_app worker -Q ingestion --loglevel=INFO            (Linux)
    celery -A app.workers.celery_app worker -Q ingestion --pool=solo --loglevel=INFO (Windows dev)
"""

from __future__ import annotations

from celery import Celery

from app.config import get_settings

INGESTION_QUEUE = "ingestion"

settings = get_settings()

celery_app = Celery("voiceai", broker=settings.broker_url, include=["app.workers.ingestion"])
celery_app.conf.update(
    task_default_queue=INGESTION_QUEUE,
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    # Acknowledge only after the task finishes so a crashed worker's job is redelivered.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # Must exceed the longest ingestion; otherwise Redis redelivers a still-running task.
    broker_transport_options={"visibility_timeout": 3600},
    broker_connection_retry_on_startup=True,
    task_time_limit=1800,
    task_soft_time_limit=1500,
)

app = celery_app  # `celery -A app.workers.celery_app` looks for `app` or `celery`
