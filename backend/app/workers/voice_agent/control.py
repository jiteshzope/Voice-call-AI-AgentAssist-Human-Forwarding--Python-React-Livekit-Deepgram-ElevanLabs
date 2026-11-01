"""Per-call control loop for the AI session: registration, handoff completion and failure notices.

A pub/sub message wakes the loop immediately; a 2-second timeout makes it re-read the Redis call hash anyway, so a
lost message cannot leave the AI talking over the human receptionist.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from redis.asyncio import Redis

from app.realtime.channels import call_key, voice_channel
from app.workers.voice_agent.api_client import InternalApi

logger = logging.getLogger(__name__)

RECONCILE_INTERVAL_S = 2.0


@dataclass
class ControlCallbacks:
    """Hooks into the live AgentSession (kept abstract so the loop is testable without LiveKit)."""

    hand_over: Callable[[dict[str, str]], Awaitable[None]]  # speak transfer line, stop audio, close session
    handoff_failed: Callable[[dict], Awaitable[None]]  # tell the caller nobody is available
    call_ended: Callable[[str], Awaitable[None]]  # shut the job down


async def run_call_control(
    redis: Redis,
    api: InternalApi,
    call_id: str,
    voice_session_id: str,
    callbacks: ControlCallbacks,
    *,
    registered: asyncio.Event | None = None,
) -> str:
    async with redis.pubsub() as pubsub:
        await pubsub.subscribe(voice_channel(voice_session_id))
        # Register only after subscribing, so no event addressed to this session can be missed.
        await api.worker_ready(call_id, voice_session_id)
        if registered is not None:
            registered.set()

        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=RECONCILE_INTERVAL_S)
            if message is not None:
                try:
                    event = json.loads(message["data"])
                except (TypeError, ValueError):
                    event = {}
                if event.get("type") == "handoff.failed":
                    await callbacks.handoff_failed(event)

            call = await redis.hgetall(call_key(call_id))
            if call.get("voice_session_id") != voice_session_id:
                return "superseded"  # another session owns this call now
            state = call.get("state")
            if state == "ended":
                await callbacks.call_ended(call.get("end_reason") or "ended")
                return "ended"
            if state == "human_connecting":
                await callbacks.hand_over(call)
                await api.ai_stopped(call_id, voice_session_id, call["handoff_id"])
                return "handed_off"
