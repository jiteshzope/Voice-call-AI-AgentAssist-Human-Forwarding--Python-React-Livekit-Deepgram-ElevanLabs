from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)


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


class LogUnhandledErrors:
    """Logs a failed request's traceback while the request's span is still current, so the log line carries its trace
    id. uvicorn logs it too, but after the span has ended and on loggers that do not reach the log exporter."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await self.app(scope, receive, send)
        except Exception:
            if scope["type"] in ("http", "websocket"):  # the path only: query strings carry WebSocket tickets
                logger.exception("Unhandled error in %s %s", scope.get("method", "WEBSOCKET"), scope["path"])
            raise


def install_error_handlers(app: FastAPI) -> None:
    app.add_middleware(LogUnhandledErrors)

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
