"""Does this process's telemetry actually leave it?

The SDK only logs an export failure to its own logger and goes on, so a service whose collector is missing looks
exactly like a healthy one. The OTLP exporters built here remember the outcome of their last export per signal:
`/api/health` reports it (without affecting the status code), and every service logs the moment exporting starts
working and the moment it starts failing.
"""

from __future__ import annotations

import logging
import threading

from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

logger = logging.getLogger(__name__)

OFF, STARTING, OK, FAILING = "off", "starting", "ok", "failing"


class ExportHealth:
    """Outcome of the last export of each signal in this process. `failing` while any signal's last export failed."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last: dict[str, bool] = {}
        self._reported: str | None = None

    def record(self, signal: str, ok: bool) -> None:
        with self._lock:
            self._last[signal] = ok
            state = self._state()
            if state == self._reported:
                return
            previous, self._reported = self._reported, state
            failed = sorted(s for s, good in self._last.items() if not good)
        if state == FAILING:
            logger.warning("Telemetry export failing (%s): check the collector", ", ".join(failed))
        else:
            logger.info("Telemetry export %s", "recovered" if previous == FAILING else "working")

    def _state(self) -> str:
        if not self._last:
            return STARTING
        return OK if all(self._last.values()) else FAILING

    def state(self) -> str:
        with self._lock:
            return self._state()


current = ExportHealth()


def _observed(signal: str, export):
    """Run one export and remember its outcome. The result enums of all three signals have a SUCCESS member."""
    ok = False
    try:
        result = export()
        ok = getattr(result, "name", "") == "SUCCESS"
        return result
    finally:
        current.record(signal, ok)


class _SpanExporter(OTLPSpanExporter):
    def export(self, spans):
        return _observed("traces", lambda: super(_SpanExporter, self).export(spans))


class _MetricExporter(OTLPMetricExporter):
    def export(self, metrics_data, *args, **kwargs):
        return _observed("metrics", lambda: super(_MetricExporter, self).export(metrics_data, *args, **kwargs))


class _LogExporter(OTLPLogExporter):
    def export(self, batch):
        return _observed("logs", lambda: super(_LogExporter, self).export(batch))


def span_exporter(endpoint: str, headers: dict[str, str] | None, timeout_s: float) -> OTLPSpanExporter:
    return _SpanExporter(endpoint=endpoint, headers=headers, timeout=timeout_s)


def metric_exporter(endpoint: str, headers: dict[str, str] | None, timeout_s: float) -> OTLPMetricExporter:
    return _MetricExporter(endpoint=endpoint, headers=headers, timeout=timeout_s)


def log_exporter(endpoint: str, headers: dict[str, str] | None, timeout_s: float) -> OTLPLogExporter:
    return _LogExporter(endpoint=endpoint, headers=headers, timeout=timeout_s)
