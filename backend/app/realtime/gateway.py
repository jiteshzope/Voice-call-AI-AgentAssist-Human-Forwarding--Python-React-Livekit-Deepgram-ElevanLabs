"""WebSocket gateway.

Each FastAPI process: keeps its own sockets in memory, subscribes to `api:{process_id}` (targeted events) and
`events:business:*` (business events, forwarded only to sockets this process owns, so every socket gets each event
exactly once).
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import uuid
from contextlib import suppress
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy import select

from app.deps import CurrentUser, RedisDep, require_internal_token
from app.models.identity import Business, ReceptionistAssignment, UserRole
from app.realtime.channels import BUSINESS_PATTERN, api_channel, ws_ticket_key
from app.realtime.presence import notify_user, refresh_connection, register_connection, unregister_connection
from app.realtime.registry import Connection, ConnectionRegistry
from app.telemetry import metrics as tm
from app.telemetry.runtime import heartbeats

logger = logging.getLogger(__name__)

router = APIRouter(tags=["realtime"])
internal_router = APIRouter(
    prefix="/internal/realtime", tags=["internal"], dependencies=[Depends(require_internal_token)]
)

TICKET_TTL_S = 30
IDLE_TIMEOUT_S = 60  # no heartbeat for this long → close the socket
CLOSE_UNAUTHORIZED = 4401


@router.post("/api/realtime/ticket")
async def create_ticket(user: CurrentUser, redis: RedisDep) -> dict:
    """One-time, short-lived ticket so the long-lived JWT never appears in a WebSocket URL."""
    ticket = secrets.token_urlsafe(32)
    await redis.set(
        ws_ticket_key(ticket), json.dumps({"user_id": str(user.id), "role": user.role.value}), ex=TICKET_TTL_S
    )
    return {"ticket": ticket, "expires_in": TICKET_TTL_S}


async def _business_scope(app: FastAPI, user_id: str, role: str) -> set[str]:
    async with app.state.sessionmaker() as session:
        if role == UserRole.business.value:
            rows = await session.scalars(select(Business.id).where(Business.owner_user_id == uuid.UUID(user_id)))
        elif role == UserRole.receptionist.value:
            rows = await session.scalars(
                select(ReceptionistAssignment.business_id).where(
                    ReceptionistAssignment.receptionist_id == uuid.UUID(user_id)
                )
            )
        else:
            return set()
        return {str(r) for r in rows}


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, ticket: str | None = Query(default=None)) -> None:
    app = websocket.app
    redis = app.state.redis
    claims = await redis.getdel(ws_ticket_key(ticket)) if ticket else None
    await websocket.accept()
    if not claims:
        tm.ws_rejected.add(1, {"reason": "invalid_ticket" if ticket else "missing_ticket"})
        await websocket.close(code=CLOSE_UNAUTHORIZED, reason="Invalid or expired ticket")
        return

    data = json.loads(claims)
    user_id, role = data["user_id"], data["role"]
    process_id: str = app.state.process_id
    ttl: int = app.state.settings.presence_ttl_s
    connection = Connection(
        connection_id=uuid.uuid4().hex,
        websocket=websocket,
        user_id=user_id,
        role=role,
        business_ids=await _business_scope(app, user_id, role),
    )
    registry: ConnectionRegistry = app.state.connections
    registry.add(connection)
    tm.ws_connections.add(1, {"role": role})
    close_reason = "client"
    # From here on the socket is in the registry: every exit path (including a Redis error while registering) must
    # reach the cleanup below, or this process would keep forwarding events to a dead socket.
    try:
        await register_connection(
            redis,
            user_id=user_id,
            role=role,
            process_id=process_id,
            connection_id=connection.connection_id,
            presence_ttl=ttl,
        )
        await connection.send(
            {"type": "connection.ready", "connection_id": connection.connection_id, "process_id": process_id}
        )

        hooks = getattr(app.state, "on_connect_hooks", [])
        for hook in hooks:
            with suppress(Exception):
                await hook(app, connection)

        while True:
            message = await asyncio.wait_for(websocket.receive_json(), timeout=IDLE_TIMEOUT_S)
            if isinstance(message, dict) and message.get("type") == "heartbeat":
                await refresh_connection(
                    redis,
                    user_id=user_id,
                    role=role,
                    process_id=process_id,
                    connection_id=connection.connection_id,
                    presence_ttl=ttl,
                )
                await connection.send({"type": "heartbeat.ack"})
    except WebSocketDisconnect:
        pass
    except TimeoutError:
        close_reason = "idle"  # no heartbeat: a sleeping laptop or a dead network, the browser never said goodbye
    except (RuntimeError, ValueError):
        close_reason = "protocol"
    except asyncio.CancelledError:
        close_reason = "shutdown"
        raise
    except Exception:
        close_reason = "error"
        logger.exception("WebSocket %s for user %s closed on error", connection.connection_id, user_id)
    finally:
        registry.remove(connection.connection_id)
        tm.ws_connections.add(-1, {"role": role})
        tm.ws_closed.add(1, {"role": role, "reason": close_reason})
        # Shielded: a disconnect can cancel this handler, but stale presence must still be removed.
        cleanup = asyncio.ensure_future(
            unregister_connection(redis, user_id=user_id, role=role, connection_id=connection.connection_id)
        )
        with suppress(Exception, asyncio.CancelledError):
            await asyncio.shield(cleanup)
        with suppress(Exception):
            await websocket.close()


async def _forward(app: FastAPI, message: dict[str, Any]) -> None:
    registry: ConnectionRegistry = app.state.connections
    channel: str = message["channel"]
    try:
        data = json.loads(message["data"])
    except (TypeError, ValueError):
        return
    if channel == api_channel(app.state.process_id):
        connection = registry.get(data.get("connection_id", ""))
        if connection is not None:
            await connection.send(data["payload"])
        return
    if message.get("pattern") is not None and channel.startswith("events:business:"):
        business_id = channel.rsplit(":", 1)[-1]
        for connection in registry.for_business(business_id):
            await connection.send(data)


async def run_subscriber(app: FastAPI, ready: asyncio.Event) -> None:
    """Background task (one per process): relays Redis pub/sub messages to local sockets."""
    redis = app.state.redis
    heartbeats.started("realtime_subscriber")
    while True:
        try:
            async with redis.pubsub() as pubsub:
                await pubsub.subscribe(api_channel(app.state.process_id))
                await pubsub.psubscribe(BUSINESS_PATTERN)
                ready.set()
                while True:
                    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                    heartbeats.beat("realtime_subscriber")
                    if message is None:
                        continue
                    try:
                        await _forward(app, message)
                    except Exception:
                        logger.exception("Failed to forward realtime message")
        except asyncio.CancelledError:
            raise
        except Exception:
            heartbeats.failed("realtime_subscriber")
            logger.exception("Realtime subscriber lost its Redis connection; reconnecting")
            await asyncio.sleep(1)


class NotifyRequest(BaseModel):
    user_id: str
    payload: dict[str, Any]


@internal_router.post("/notify")
async def internal_notify(body: NotifyRequest, redis: RedisDep) -> dict:
    """Lets workers (or tests) push an event to a user regardless of which process holds their socket."""
    return {"published": await notify_user(redis, body.user_id, body.payload)}
