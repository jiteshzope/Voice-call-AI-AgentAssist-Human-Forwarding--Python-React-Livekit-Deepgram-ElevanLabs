from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError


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


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
