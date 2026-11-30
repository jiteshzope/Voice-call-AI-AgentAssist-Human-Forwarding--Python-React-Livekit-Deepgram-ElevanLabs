"""Second line of defence for sensitive data: strip it from spans and logs before any exporter sees them.

The first line is not recording it at all (no transcripts, phone numbers or document text in attributes; LiveKit's
provider runs with `allow_pii=False`). This processor catches what instrumentations add on their own: query
strings (`/ws?ticket=…`), `lk.pii.*` attributes, GenAI message payloads, anything whose key looks like a credential.
Alloy applies the same rules once more on the way to Grafana Cloud.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from opentelemetry.context import Context
from opentelemetry.sdk._logs import LogRecordProcessor
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor

REDACTED = "[redacted]"

# Attribute keys dropped outright. "data." is Celery's task-trace log extra (args, kwargs, return value).
DROP_PREFIXES = ("lk.pii.", "enduser.", "user.", "gen_ai.input.", "gen_ai.output.", "gen_ai.tool.call.", "data.")
DROP_KEYS = frozenset(
    {
        "gen_ai.system_instructions",
        "gen_ai.prompt",
        "gen_ai.completion",
        "url.query",
        "http.request.header.authorization",
        "http.request.header.cookie",
        "http.request.header.x-internal-token",
        "http.response.header.set-cookie",
    }
)
# Keys that may legitimately exist but whose values are a credential or personal data.
SECRET_KEY = re.compile(r"(?i)(authorization|password|passwd|secret|token|api[_-]?key|cookie|credential|phone)")
# URL-valued attributes: the query string is removed, the rest stays.
URL_KEYS = frozenset({"url.full", "http.url", "http.target", "http.request.url", "server.address.url"})
MAX_VALUE_LENGTH = 2048


def strip_query(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return REDACTED
    if not parts.query and not parts.fragment:
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def redact_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Returns a redacted copy, or None when nothing had to change (so callers can skip rebinding)."""
    if not attributes:
        return None
    changed = False
    out: dict[str, Any] = {}
    for key, value in attributes.items():
        if key.startswith(DROP_PREFIXES) or key in DROP_KEYS:
            changed = True
            continue
        if key in URL_KEYS and isinstance(value, str):
            stripped = strip_query(value)
            if stripped != value:
                changed = True
            out[key] = stripped
            continue
        if SECRET_KEY.search(key) and not key.endswith((".count", ".length", "_count")):
            out[key] = REDACTED
            changed = True
            continue
        if isinstance(value, str) and len(value) > MAX_VALUE_LENGTH:
            out[key] = value[:MAX_VALUE_LENGTH] + "…"
            changed = True
            continue
        out[key] = value
    return out if changed else None


class RedactingSpanProcessor(SpanProcessor):
    """Registered before the exporting processor: `on_end` rewrites the shared snapshot that the exporter then
    serialises. Attributes are rebound, not mutated (the snapshot's mapping is frozen once the span ends)."""

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        pass

    def on_end(self, span: ReadableSpan) -> None:
        redacted = redact_attributes(span.attributes)
        if redacted is not None:
            span._attributes = redacted  # noqa: SLF001 - the SDK offers no public rebind
        events = span.events
        if events and any(redact_attributes(e.attributes) is not None for e in events):
            from opentelemetry.sdk.trace import Event

            span._events = [  # noqa: SLF001
                Event(name=e.name, attributes=redact_attributes(e.attributes) or e.attributes, timestamp=e.timestamp)
                for e in events
            ]

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


class RedactingLogProcessor(LogRecordProcessor):
    def on_emit(self, log_data) -> None:  # ReadWriteLogRecord in SDK ≥ 1.35, LogData before
        record = getattr(log_data, "log_record", log_data)
        redacted = redact_attributes(record.attributes)
        if redacted is not None:
            try:
                record.attributes.clear()
                record.attributes.update(redacted)
            except (AttributeError, TypeError):  # immutable container: rebind
                record.attributes = redacted

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True
