"""Trace context across process boundaries that no library propagates for us.

- Outbox rows (`payload["trace"]`): the API's upload span → dispatcher → Celery → ingestion, one trace.
- LiveKit dispatch metadata (`metadata["trace"]`): `POST /api/calls/start` → the voice job (as a span link).
- Redis pub/sub control messages (`payload["trace"]`): the API transition → the voice session's reaction (link).

Carriers are the W3C `traceparent` / `tracestate` headers, so anything that understands OpenTelemetry can read them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.propagate import extract, inject

TRACE_KEY = "trace"


def inject_carrier() -> dict[str, str]:
    """The current span's context as a serialisable dict (empty when there is no active span)."""
    carrier: dict[str, str] = {}
    inject(carrier)
    return carrier


def with_trace(payload: dict[str, Any]) -> dict[str, Any]:
    """Copy of `payload` with the current trace context under `TRACE_KEY` (unchanged when no span is active)."""
    carrier = inject_carrier()
    return {**payload, TRACE_KEY: carrier} if carrier else payload


def extract_context(payload: Mapping[str, Any] | None) -> otel_context.Context | None:
    """The remote context stored by `with_trace`, or None when the payload carries none."""
    carrier = (payload or {}).get(TRACE_KEY)
    if not isinstance(carrier, Mapping) or not carrier:
        return None
    ctx = extract(dict(carrier))
    return ctx if trace.get_current_span(ctx).get_span_context().is_valid else None


def link_from(payload: Mapping[str, Any] | None, **attributes: Any) -> list[trace.Link]:
    """A span link to the remote context in `payload` (empty list when there is none). Links tie two traces
    together without pretending that one caused the other synchronously."""
    ctx = extract_context(payload)
    if ctx is None:
        return []
    return [trace.Link(trace.get_current_span(ctx).get_span_context(), attributes or None)]
