"""Receptionist presence and user-connection routing records in Redis (ids only, never socket objects).

Keys: `presence:{receptionist}` (which process/socket to ring; TTL refreshed by heartbeats) and
`wsconn:user:{user}` (every live socket of a user → its process; TTL refreshed by heartbeats). Both expire on their
own when a process dies, so a stale record can never outlive its socket by more than one TTL.
"""

from __future__ import annotations

import json
import time
from typing import Any

from redis.asyncio import Redis

from app.realtime.channels import api_channel, presence_key, user_connections_key

USER_CONNECTIONS_TTL_S = 60

# Refresh the TTL only when this connection owns the presence; re-create it if it expired while we were connected.
# An older connection can therefore never extend or overwrite a newer connection's presence.
REFRESH_PRESENCE = """
local current = redis.call('GET', KEYS[1])
if not current then
  redis.call('SET', KEYS[1], ARGV[3], 'EX', ARGV[2])
  return 2
end
local ok, data = pcall(cjson.decode, current)
if ok and data['connection_id'] == ARGV[1] then
  redis.call('EXPIRE', KEYS[1], ARGV[2])
  return 1
end
return 0
"""

# Delete only if this connection still owns the presence record.
DELETE_PRESENCE = """
local current = redis.call('GET', KEYS[1])
if not current then return 0 end
local ok, data = pcall(cjson.decode, current)
if ok and data['connection_id'] == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


def presence_value(process_id: str, connection_id: str) -> str:
    return json.dumps({"process_id": process_id, "connection_id": connection_id, "since": int(time.time())})


async def register_connection(
    redis: Redis, *, user_id: str, role: str, process_id: str, connection_id: str, presence_ttl: int
) -> None:
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(user_connections_key(user_id), connection_id, process_id)
        pipe.expire(user_connections_key(user_id), USER_CONNECTIONS_TTL_S)
        if role == "receptionist":
            # A new connection takes over presence (most recent dashboard wins).
            pipe.set(presence_key(user_id), presence_value(process_id, connection_id), ex=presence_ttl)
        await pipe.execute()


async def refresh_connection(
    redis: Redis, *, user_id: str, role: str, process_id: str, connection_id: str, presence_ttl: int
) -> int | None:
    # HSET then EXPIRE in one MULTI: if the hash had just expired, HSET recreates it and EXPIRE re-arms the TTL in the
    # same step, so a routing record can never be left behind without an expiry.
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(user_connections_key(user_id), connection_id, process_id)
        pipe.expire(user_connections_key(user_id), USER_CONNECTIONS_TTL_S)
        await pipe.execute()
    if role != "receptionist":
        return None
    return int(
        await redis.eval(
            REFRESH_PRESENCE,
            1,
            presence_key(user_id),
            connection_id,
            presence_ttl,
            presence_value(process_id, connection_id),
        )
    )


async def unregister_connection(redis: Redis, *, user_id: str, role: str, connection_id: str) -> None:
    await redis.hdel(user_connections_key(user_id), connection_id)
    if role == "receptionist":
        await redis.eval(DELETE_PRESENCE, 1, presence_key(user_id), connection_id)


async def get_presence(redis: Redis, receptionist_id: str) -> dict[str, Any] | None:
    raw = await redis.get(presence_key(receptionist_id))
    return json.loads(raw) if raw else None


async def notify_user(redis: Redis, user_id: str, payload: dict[str, Any]) -> int:
    """Deliver an event to every socket of a user, whichever FastAPI process holds it. Returns publishes made."""
    routes = await redis.hgetall(user_connections_key(user_id))
    for connection_id, process_id in routes.items():
        await redis.publish(api_channel(process_id), json.dumps({"connection_id": connection_id, "payload": payload}))
    return len(routes)


async def notify_connection(redis: Redis, process_id: str, connection_id: str, payload: dict[str, Any]) -> None:
    await redis.publish(api_channel(process_id), json.dumps({"connection_id": connection_id, "payload": payload}))
