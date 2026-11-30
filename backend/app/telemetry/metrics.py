"""Domain instruments (see docs/plan/telemetry.md for the catalogue and the questions each one answers).

Instruments are created from the global meter at import time; the API hands out proxies that start recording
once `configure` installs the real MeterProvider. Labels are bounded enumerations: never put ids, numbers or
free text in them (Prometheus/Mimir series explode) — ids belong on spans and logs.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

from opentelemetry import metrics

meter = metrics.get_meter("voiceai")

# ---------- calls ----------
calls_started = meter.create_counter("voiceai.calls.started", unit="{call}", description="Calls created")
calls_ended = meter.create_counter(
    "voiceai.calls.ended", unit="{call}", description="Calls ended, by reason and the state they were in"
)
call_duration = meter.create_histogram("voiceai.call.duration", unit="s", description="Call start → end")
call_ai_connect_latency = meter.create_histogram(
    "voiceai.call.ai_connect_latency", unit="s", description="Call start → voice worker registered (worker-ready)"
)
calls_reaped = meter.create_counter(
    "voiceai.calls.reaped", unit="{call}", description="Calls ended by the stale-call reaper, by reason"
)

# ---------- handoff ----------
handoff_requests = meter.create_counter(
    "voiceai.handoff.requests", unit="{request}", description="Handoff requests by immediate result"
)
handoff_offers = meter.create_counter(
    "voiceai.handoff.offers", unit="{offer}", description="Receptionist offers by outcome"
)
handoff_completed = meter.create_counter(
    "voiceai.handoff.completed", unit="{handoff}", description="Calls that reached human_active, by how"
)
handoff_failed = meter.create_counter(
    "voiceai.handoff.failed", unit="{handoff}", description="Handoffs that found nobody, by reason"
)
handoff_time_to_human = meter.create_histogram(
    "voiceai.handoff.time_to_human", unit="s", description="Handoff requested → human on the line"
)
handoff_deadlines_expired = meter.create_counter(
    "voiceai.handoff.deadlines_expired", unit="{deadline}", description="Expired waiting states handled by the sweeper"
)

# ---------- api / realtime ----------
webhooks_livekit = meter.create_counter(
    "voiceai.webhooks.livekit", unit="{event}", description="LiveKit webhook deliveries by event and outcome"
)
ws_connections = meter.create_up_down_counter(
    "voiceai.ws.connections", unit="{connection}", description="Open WebSockets in this process, by role"
)

# ---------- outbox / ingestion ----------
outbox_dispatched = meter.create_counter(
    "voiceai.outbox.dispatched", unit="{event}", description="Outbox rows handled, by event type and result"
)
outbox_wait = meter.create_histogram(
    "voiceai.outbox.wait", unit="s", description="Outbox row created → dispatched (dispatcher lag)"
)
ingestion_queue_wait = meter.create_histogram(
    "voiceai.ingestion.queue_wait", unit="s", description="Celery publish → task start (queue lag)"
)
ingestion_stage_duration = meter.create_histogram(
    "voiceai.ingestion.stage_duration", unit="s", description="Ingestion stage durations"
)
ingestion_jobs = meter.create_counter(
    "voiceai.ingestion.jobs", unit="{job}", description="Ingestion task outcomes"
)
ingestion_chunks = meter.create_histogram(
    "voiceai.ingestion.chunks", unit="{chunk}", description="Chunks produced per document"
)

# ---------- voice worker ----------
voice_jobs = meter.create_counter("voiceai.voice.jobs", unit="{job}", description="Voice jobs by outcome")
voice_startup = meter.create_histogram(
    "voiceai.voice.startup", unit="s", description="Job entrypoint → agent session started"
)
voice_tool_calls = meter.create_counter(
    "voiceai.voice.tool_calls", unit="{call}", description="AI tool calls by tool and outcome"
)
voice_tool_latency = meter.create_histogram(
    "voiceai.voice.tool_latency", unit="s", description="AI tool call round trip to the API"
)
voice_control_transitions = meter.create_counter(
    "voiceai.voice.control.transitions",
    unit="{transition}",
    description="Control-loop transitions and whether pub/sub or the periodic reconcile delivered them",
)
voice_control_redis_errors = meter.create_counter(
    "voiceai.voice.control.redis_errors", unit="{error}", description="Redis failures in the call control loop"
)

# ---------- gauges registered by the dispatcher ----------


def register_outbox_gauges(pending_count: Callable[[], int | None], oldest_age_s: Callable[[], float | None]) -> None:
    """Observable gauges, read on every metric export (dispatcher only: one process must own them)."""

    def observe_pending(_options):
        value = pending_count()
        if value is not None:
            yield metrics.Observation(value)

    def observe_oldest(_options):
        value = oldest_age_s()
        if value is not None:
            yield metrics.Observation(value)

    meter.create_observable_gauge(
        "voiceai.outbox.pending", callbacks=[observe_pending], unit="{event}", description="Pending outbox rows"
    )
    meter.create_observable_gauge(
        "voiceai.outbox.oldest_pending_age",
        callbacks=[observe_oldest],
        unit="s",
        description="Age of the oldest pending outbox row (0 when none): a growing value means nothing dispatches",
    )


@contextmanager
def timed(histogram: metrics.Histogram, **attributes: Any):
    """Record the block's wall time in seconds."""
    start = time.perf_counter()
    try:
        yield
    finally:
        histogram.record(time.perf_counter() - start, attributes=attributes or None)
