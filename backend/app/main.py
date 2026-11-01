from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api import admin, auth, business, documents, health, me, receptionist
from app.config import Settings, get_settings
from app.db import create_engine_for, create_sessionmaker
from app.errors import install_error_handlers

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
        logger.info("FastAPI process %s started", app.state.process_id)
        try:
            yield
        finally:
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
    for module in (health, auth, admin, me, business, receptionist):
        app.include_router(module.router)
    app.include_router(documents.business_router)
    app.include_router(documents.receptionist_router)
    return app


app = create_app()
