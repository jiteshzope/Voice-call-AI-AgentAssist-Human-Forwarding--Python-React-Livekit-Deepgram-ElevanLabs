from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api import (
    admin,
    auth,
    business,
    calls,
    documents,
    handoff,
    health,
    internal_calls,
    knowledge,
    me,
    receptionist,
)
from app.config import Settings, get_settings
from app.db import create_engine_for, create_sessionmaker
from app.errors import install_error_handlers
from app.realtime import gateway
from app.realtime.registry import ConnectionRegistry
from app.services.handoff import HandoffService, call_end_hook
from app.services.livekit_service import RoomService

logger = logging.getLogger("voiceai")


async def _sweep_offers(app: FastAPI) -> None:
    """Every process sweeps expired handoff offers; Redis ZREM ensures each offer is handled exactly once."""
    while True:
        try:
            await HandoffService(app.state).sweep_expired()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Offer sweeper iteration failed")
        await asyncio.sleep(1)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.assert_production_ready()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Everything here is per OS process: each FastAPI process gets its own id, pools and (later) socket registry.
        app.state.settings = settings
        app.state.process_id = uuid4().hex
        app.state.engine = create_engine_for(settings)
        app.state.sessionmaker = create_sessionmaker(app.state.engine)
        app.state.redis = Redis.from_url(
            settings.redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=5
        )
        app.state.room_service = RoomService(settings)
        app.state.call_end_hooks = [call_end_hook]  # release the receptionist, notify the voice session
        # Live sockets owned by this process, plus the subscriber relaying Redis pub/sub events to them.
        app.state.connections = ConnectionRegistry()
        subscriber_ready = asyncio.Event()
        subscriber = asyncio.create_task(gateway.run_subscriber(app, subscriber_ready))
        with suppress(TimeoutError):
            await asyncio.wait_for(subscriber_ready.wait(), timeout=5)
        sweeper = asyncio.create_task(_sweep_offers(app))
        logger.info("FastAPI process %s started", app.state.process_id)
        try:
            yield
        finally:
            for task in (subscriber, sweeper):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await app.state.redis.aclose()
            await app.state.engine.dispose()

    app = FastAPI(title="Voice-AI Receptionist API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(app)
    for module in (health, auth, admin, me, business, receptionist, calls, internal_calls, handoff):
        app.include_router(module.router)
    app.include_router(documents.business_router)
    app.include_router(documents.receptionist_router)
    app.include_router(gateway.router)
    app.include_router(gateway.internal_router)
    app.include_router(knowledge.router)
    app.include_router(knowledge.internal_router)
    return app


app = create_app()
