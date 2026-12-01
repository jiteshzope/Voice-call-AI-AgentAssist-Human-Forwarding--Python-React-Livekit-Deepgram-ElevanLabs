from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import trace
from sqlalchemy.exc import IntegrityError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

UNEXPECTED_ERROR = "Something went wrong on our side. Please try again."


class DomainError(Exception):
    """Raised by services; rendered as `{"detail": ...}` with the given HTTP status."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class NotFound(DomainError):
    def __init__(self, detail: str = "Not found"):
        super().__init__(404, detail)


class Conflict(DomainError):
    def __init__(self, detail: str):
        super().__init__(409, detail)


class Invalid(DomainError):
    def __init__(self, detail: str):
        super().__init__(422, detail)


def sqlstate(exc: IntegrityError) -> str | None:
    orig = exc.orig
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


UNIQUE_VIOLATION = "23505"
EXCLUSION_VIOLATION = "23P01"


class HandleUnhandledErrors:
    """Turns an unexpected exception into a logged 500 response, inside the application.

    Logging here happens while the request's span is still current, so the line carries its trace id (uvicorn would log
    it after the span has ended, on loggers that do not reach the log exporter).

    Answering here keeps the connection usable. Starlette's default sends a 500 and then re-raises; uvicorn reacts by
    closing the connection without announcing it, and the next request of that client, however unrelated, fails with a
    ReadError. The voice worker keeps connections alive: a failed knowledge search would take the booking after it
    down. Only when a response was already under way must the connection be broken off, so the client notices."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        response_started = False

        async def observed_send(message: Message) -> None:
            nonlocal response_started
            response_started = response_started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, observed_send)
        except Exception as exc:
            # The path only: query strings carry WebSocket tickets.
            logger.exception("Unhandled error in %s %s", scope.get("method", "WEBSOCKET"), scope["path"])
            if scope["type"] != "http" or response_started:
                raise
            trace.get_current_span().record_exception(exc)  # the instrumentation no longer sees it
            response = JSONResponse(status_code=500, content={"detail": UNEXPECTED_ERROR})
            await response(scope, receive, send)


def install_error_handlers(app: FastAPI) -> None:
    """Call before adding CORSMiddleware: the middleware added last is the outermost, and an error response without
    CORS headers reaches a browser only as an unexplained network failure."""
    app.add_middleware(HandleUnhandledErrors)

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
