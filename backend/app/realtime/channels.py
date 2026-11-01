"""Redis key and pub/sub channel names shared by FastAPI processes and workers."""

from __future__ import annotations

import json
from typing import Any


def api_channel(process_id: str) -> str:
    """Each FastAPI process subscribes to its own channel; events carry the target connection id."""
    return f"api:{process_id}"


def voice_channel(voice_session_id: str) -> str:
    """Control channel for one call's AI voice session."""
    return f"voice:{voice_session_id}"


def business_channel(business_id: str) -> str:
    """Events for a business owner (document status, bookings)."""
    return f"events:business:{business_id}"


BUSINESS_PATTERN = "events:business:*"


def presence_key(receptionist_id: str) -> str:
    return f"presence:{receptionist_id}"


def busy_key(receptionist_id: str) -> str:
    return f"busy:{receptionist_id}"


def user_connections_key(user_id: str) -> str:
    return f"wsconn:user:{user_id}"


def call_key(call_id: str) -> str:
    return f"call:{call_id}"


def ws_ticket_key(ticket: str) -> str:
    return f"wsticket:{ticket}"


RECEPTIONISTS_SET = "receptionists"


def publish_business_event_sync(redis_client, business_id: str, payload: dict[str, Any]) -> None:
    redis_client.publish(business_channel(business_id), json.dumps(payload, default=str))


async def publish_business_event(redis_client, business_id: str, payload: dict[str, Any]) -> None:
    await redis_client.publish(business_channel(business_id), json.dumps(payload, default=str))
