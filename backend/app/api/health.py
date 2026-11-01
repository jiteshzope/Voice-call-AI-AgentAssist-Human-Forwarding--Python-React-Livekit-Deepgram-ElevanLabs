from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

router = APIRouter(tags=["health"])


async def _check_database(request: Request) -> str:
    try:
        async with request.app.state.engine.connect() as conn:
            await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=3)
        return "ok"
    except Exception:
        return "error"


async def _check_redis(request: Request) -> str:
    try:
        await asyncio.wait_for(request.app.state.redis.ping(), timeout=3)
        return "ok"
    except Exception:
        return "error"


@router.get("/api/health")
async def health(request: Request, response: Response) -> dict:
    database, redis = await asyncio.gather(_check_database(request), _check_redis(request))
    ok = database == "ok" and redis == "ok"
    response.status_code = 200 if ok else 503
    return {
        "status": "ok" if ok else "degraded",
        "database": database,
        "redis": redis,
        "process_id": request.app.state.process_id,
    }
