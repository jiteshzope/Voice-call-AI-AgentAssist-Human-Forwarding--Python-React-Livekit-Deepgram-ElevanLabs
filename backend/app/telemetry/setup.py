"""One OpenTelemetry SDK per OS process: resource, OTLP/HTTP exporters, bounded shutdown, log correlation.

`configure` is idempotent: the first call in a process wins (tests configure in-memory exporters before the app
does; the app's later call then finds telemetry already set up). Telemetry never blocks the caller: spans, metrics
and logs are batched on background threads with short export timeouts, and shutdown is bounded.
"""

from __future__ import annotations

import atexit
import logging
import os
import socket
import threading
import time
from dataclasses import dataclass
from urllib.parse import unquote

from opentelemetry import metrics as metrics_api
from opentelemetry import trace as trace_api
from opentelemetry._logs import set_logger_provider
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor, LogExporter
from opentelemetry.sdk.metrics import Histogram, MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

from app.config import Settings, get_settings
from app.telemetry.redaction import RedactingLogProcessor, RedactingSpanProcessor

logger = logging.getLogger(__name__)

SERVICE_NAMESPACE = "voiceai"
APP_VERSION = "0.1.0"
EXPORT_TIMEOUT_S = 10.0
BATCH_DELAY_MS = 2000
SHUTDOWN_TIMEOUT_S = 5.0
# Latency histograms are recorded in seconds; the SDK's default buckets (0..10000) are meant for milliseconds.
SECONDS_BUCKETS = (
    0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0, 600.0, 1800.0
)
CONSOLE_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


@dataclass
class Telemetry:
    enabled: bool
    service_name: str
    resource: Resource
    tracer_provider: TracerProvider | None = None
    meter_provider: MeterProvider | None = None
    logger_provider: LoggerProvider | None = None
    log_handler: logging.Handler | None = None

    def force_flush(self, timeout_s: float = SHUTDOWN_TIMEOUT_S) -> None:
        if not self.enabled:
            return
        _run_bounded(
            [
                p.force_flush
                for p in (self.tracer_provider, self.meter_provider, self.logger_provider)
                if p is not None
            ],
            timeout_s,
        )

    def shutdown(self, timeout_s: float = SHUTDOWN_TIMEOUT_S) -> None:
        """Flush and stop the exporters, never waiting longer than `timeout_s` in total (an unreachable collector
        must not stall a process exit; unsent telemetry is dropped)."""
        if not self.enabled:
            return
        if self.log_handler is not None:
            logging.getLogger().removeHandler(self.log_handler)
            self.log_handler = None
        providers = [p for p in (self.tracer_provider, self.meter_provider, self.logger_provider) if p is not None]
        self.tracer_provider = self.meter_provider = self.logger_provider = None
        self.enabled = False
        _run_bounded([p.shutdown for p in providers], timeout_s)


_lock = threading.Lock()
_state: Telemetry | None = None


def current() -> Telemetry | None:
    return _state


def configure(
    role: str,
    settings: Settings | None = None,
    *,
    span_exporter: SpanExporter | None = None,
    metric_reader: MetricReader | None = None,
    log_exporter: LogExporter | None = None,
    console: bool = True,
) -> Telemetry:
    """Set up the SDK for this process. `role` is api | voice | ingestion | dispatcher. `console=False` leaves the
    root console handler to the host framework (LiveKit's CLI formats and relays its own).

    Explicit exporters/readers (tests) enable telemetry without an endpoint. Without them and without
    `OTEL_EXPORTER_OTLP_ENDPOINT`, the global providers stay the API's no-ops: instrumented code keeps working and
    costs nothing."""
    global _state
    with _lock:
        settings = settings or get_settings()
        service_name = settings.otel_service_name or f"{SERVICE_NAMESPACE}-{role}"
        endpoint = (settings.otel_exporter_otlp_endpoint or "").strip().rstrip("/") or None
        explicit = span_exporter is not None or metric_reader is not None or log_exporter is not None
        # A disabled state is "not configured yet": a later call that brings an endpoint or exporters upgrades it
        # (the test session installs in-memory exporters after modules imported at collection time created the app).
        if _state is not None and (_state.enabled or not (explicit or endpoint)):
            return _state
        if console:
            install_console_logging()
        if endpoint is None and not explicit:
            _state = Telemetry(enabled=False, service_name=service_name, resource=Resource.get_empty())
            logger.info("Telemetry disabled for %s (OTEL_EXPORTER_OTLP_ENDPOINT is not set)", service_name)
            return _state
        try:
            _state = _build(service_name, settings, endpoint, span_exporter, metric_reader, log_exporter)
        except Exception:  # telemetry must never take a service down
            logger.exception("Telemetry setup failed; continuing without it")
            _state = Telemetry(enabled=False, service_name=service_name, resource=Resource.get_empty())
            return _state
        atexit.register(_state.shutdown)
        logger.info("Telemetry enabled: %s -> %s", service_name, endpoint or "custom exporters")
        return _state


def shutdown(timeout_s: float = SHUTDOWN_TIMEOUT_S) -> None:
    if _state is not None:
        _state.shutdown(timeout_s)


def _build(
    service_name: str,
    settings: Settings,
    endpoint: str | None,
    span_exporter: SpanExporter | None,
    metric_reader: MetricReader | None,
    log_exporter: LogExporter | None,
) -> Telemetry:
    resource = build_resource(service_name, settings)
    headers = parse_headers(settings.otel_exporter_otlp_headers)

    if span_exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        span_exporter = OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", headers=headers, timeout=EXPORT_TIMEOUT_S)
    ratio = min(max(settings.otel_traces_sampler_arg, 0.0), 1.0)
    tracer_provider = TracerProvider(
        resource=resource, sampler=ParentBased(TraceIdRatioBased(ratio)), shutdown_on_exit=False
    )
    tracer_provider.add_span_processor(RedactingSpanProcessor())  # before the exporter: rewrites the snapshot
    tracer_provider.add_span_processor(
        BatchSpanProcessor(
            span_exporter,
            max_queue_size=4096,
            schedule_delay_millis=BATCH_DELAY_MS,
            export_timeout_millis=int(EXPORT_TIMEOUT_S * 1000),
        )
    )
    trace_api.set_tracer_provider(tracer_provider)

    if metric_reader is None:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

        metric_reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics", headers=headers, timeout=EXPORT_TIMEOUT_S),
            export_interval_millis=settings.otel_metric_export_interval_s * 1000,
            export_timeout_millis=int(EXPORT_TIMEOUT_S * 1000),
        )
    meter_provider = MeterProvider(
        resource=resource, metric_readers=[metric_reader], views=metric_views(), shutdown_on_exit=False
    )
    metrics_api.set_meter_provider(meter_provider)

    if log_exporter is None:
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter

        log_exporter = OTLPLogExporter(endpoint=f"{endpoint}/v1/logs", headers=headers, timeout=EXPORT_TIMEOUT_S)
    logger_provider = LoggerProvider(resource=resource, shutdown_on_exit=False)
    logger_provider.add_log_record_processor(RedactingLogProcessor())
    logger_provider.add_log_record_processor(
        BatchLogRecordProcessor(
            log_exporter, schedule_delay_millis=BATCH_DELAY_MS, export_timeout_millis=int(EXPORT_TIMEOUT_S * 1000)
        )
    )
    set_logger_provider(logger_provider)
    handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider, log_code_attributes=True)
    handler.addFilter(_not_telemetry_internals)
    logging.getLogger().addHandler(handler)

    return Telemetry(
        enabled=True,
        service_name=service_name,
        resource=resource,
        tracer_provider=tracer_provider,
        meter_provider=meter_provider,
        logger_provider=logger_provider,
        log_handler=handler,
    )


def build_resource(service_name: str, settings: Settings) -> Resource:
    """Identity of this process. `service.instance.id` includes the pid: several processes share one Railway
    replica (two uvicorn workers, Celery children, LiveKit job processes) and must not emit identical series."""
    replica = os.environ.get("RAILWAY_REPLICA_ID") or socket.gethostname()
    version = (os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "")[:12] or APP_VERSION
    environment = settings.deployment_environment or settings.app_env
    attributes: dict[str, str | int] = {
        "service.name": service_name,
        "service.namespace": SERVICE_NAMESPACE,
        "service.version": version,
        "service.instance.id": f"{replica}:{os.getpid()}",
        "deployment.environment": environment,  # Grafana Cloud promotes this one to a label
        "deployment.environment.name": environment,
        "process.pid": os.getpid(),
    }
    if os.environ.get("RAILWAY_SERVICE_NAME"):
        attributes["cloud.platform"] = "railway"
        attributes["railway.service"] = os.environ["RAILWAY_SERVICE_NAME"]
        attributes["railway.environment"] = os.environ.get("RAILWAY_ENVIRONMENT_NAME", "")
    return Resource.create(attributes)  # also merges OTEL_RESOURCE_ATTRIBUTES from the environment


def parse_headers(raw: str | None) -> dict[str, str] | None:
    """`OTEL_EXPORTER_OTLP_HEADERS` syntax: comma-separated key=value pairs, values URL-encoded."""
    if not raw:
        return None
    headers = {}
    for pair in raw.split(","):
        key, sep, value = pair.partition("=")
        if sep and key.strip():
            headers[key.strip()] = unquote(value.strip())
    return headers or None


def metric_views() -> list[View]:
    return [
        View(
            instrument_type=Histogram,
            instrument_name="*",
            instrument_unit="s",
            aggregation=ExplicitBucketHistogramAggregation(SECONDS_BUCKETS),
        )
    ]


def _not_telemetry_internals(record: logging.LogRecord) -> bool:
    """The SDK's own warnings (export failures) must not be exported through the pipeline that is failing."""
    return not record.name.startswith(("opentelemetry", "urllib3", "requests"))


class TraceFormatter(logging.Formatter):
    """Console lines carry the current trace id, so a Railway log line can be pasted into Tempo."""

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        context = trace_api.get_current_span().get_span_context()
        if context.is_valid:
            line = f"{line} trace_id={context.trace_id:032x} span_id={context.span_id:016x}"
        return line


_console_installed = False


def install_console_logging(level: int = logging.INFO) -> None:
    """Root stream handler with trace ids (uvicorn and Celery only configure their own loggers). Idempotent."""
    global _console_installed
    root = logging.getLogger()
    if not _console_installed:
        if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, LoggingHandler) for h in root.handlers):
            handler = logging.StreamHandler()
            handler.setFormatter(TraceFormatter(CONSOLE_FORMAT))
            root.addHandler(handler)
        _console_installed = True
    if root.level == logging.NOTSET or root.level > level:
        root.setLevel(level)
    for name in ("app", "voiceai"):
        logging.getLogger(name).setLevel(level)


def _run_bounded(actions: list, timeout_s: float) -> None:
    """Each action on its own daemon thread, waiting at most `timeout_s` for all of them together. A provider's
    shutdown joins its exporter thread with a long default timeout; an unreachable collector must not hold the
    process. Whatever has not finished is abandoned with the daemon thread."""
    threads = [threading.Thread(target=_swallow(action), daemon=True) for action in actions]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + timeout_s
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))


def _swallow(action):
    def run() -> None:
        try:
            action()
        except Exception:  # pragma: no cover - best effort at exit
            pass

    return run
