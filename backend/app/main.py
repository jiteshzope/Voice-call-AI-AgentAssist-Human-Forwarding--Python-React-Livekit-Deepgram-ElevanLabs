from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api import admin, auth, business, calls, documents, health, internal_calls, knowledge, me, receptionist
from app.config import Settings, get_settings
from app.db import create_engine_for, create_sessionmaker
from app.errors import install_error_handlers
from app.realtime import gateway
from app.realtime.registry import ConnectionRegistry
from app.services.livekit_service import RoomService

logger = logging.getLogger("voiceai")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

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
        app.state.call_end_hooks = []  # extra cleanup when a call ends (handoff release is added in F11)
        # Live sockets owned by this process, plus the subscriber relaying Redis pub/sub events to them.
        app.state.connections = ConnectionRegistry()
        subscriber_ready = asyncio.Event()
        subscriber = asyncio.create_task(gateway.run_subscriber(app, subscriber_ready))
        with suppress(TimeoutError):
            await asyncio.wait_for(subscriber_ready.wait(), timeout=5)
        logger.info("FastAPI process %s started", app.state.process_id)
        try:
            yield
        finally:
            subscriber.cancel()
            with suppress(asyncio.CancelledError):
                await subscriber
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
    for module in (health, auth, admin, me, business, receptionist, calls, internal_calls):
        app.include_router(module.router)
    app.include_router(documents.business_router)
    app.include_router(documents.receptionist_router)
    app.include_router(gateway.router)
    app.include_router(gateway.internal_router)
    app.include_router(knowledge.router)
    app.include_router(knowledge.internal_router)
    return app


app = create_app()
