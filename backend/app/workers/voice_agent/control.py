"""Per-call control loop for the AI session: registration, handoff completion and failure notices.

Everything is driven from the Redis call hash. A pub/sub message only wakes the loop early; a 2-second timeout makes
it re-read the hash anyway, so a lost message can neither leave the AI talking over the human receptionist nor hide
a failed handoff (the API records failures in the hash as well as publishing them).

Outcomes: "ended", "handed_off", "superseded" (another voice session owns the call), "lost" (the routing record or
Redis itself is gone for too long). The job shuts down on every one of them.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.realtime.channels import call_key, voice_channel
from app.workers.voice_agent.api_client import InternalApi, InternalApiError

logger = logging.getLogger(__name__)

RECONCILE_INTERVAL_S = 2.0
MAX_CONSECUTIVE_REDIS_FAILURES = 15  # roughly 30 s of Redis being unreachable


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
        # A failure recorded before this session existed belongs to an earlier attempt: never replay it.
        seen_failure = (await redis.hgetall(call_key(call_id))).get("handoff_failed_at")

        redis_failures = 0
        while True:
            try:
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=RECONCILE_INTERVAL_S)
                call = await redis.hgetall(call_key(call_id))
            except (RedisError, OSError) as exc:
                redis_failures += 1
                if redis_failures >= MAX_CONSECUTIVE_REDIS_FAILURES:
                    logger.error("Call %s: Redis unreachable for too long, giving up control (%s)", call_id, exc)
                    return "lost"
                logger.warning("Call %s: Redis error in control loop (%d): %s", call_id, redis_failures, exc)
                await asyncio.sleep(min(0.2 * 2**redis_failures, RECONCILE_INTERVAL_S))
                continue
            redis_failures = 0
            if message is not None:
                _log_message(call_id, message)

            if not call:
                logger.error("Call %s: routing record vanished; stopping", call_id)
                return "lost"
            if call.get("voice_session_id") != voice_session_id:
                return "superseded"  # another session owns this call now
            state = call.get("state")
            if state == "ended":
                await callbacks.call_ended(call.get("end_reason") or "ended")
                return "ended"
            if state == "human_connecting":
                await callbacks.hand_over(call)
                await _acknowledge_stop(api, call_id, voice_session_id, call["handoff_id"])
                return "handed_off"
            failed_at = call.get("handoff_failed_at")
            if failed_at and failed_at != seen_failure:
                seen_failure = failed_at
                await callbacks.handoff_failed(
                    {"type": "handoff.failed", "call_id": call_id, "reason": call.get("handoff_failure") or "unknown"}
                )


def _log_message(call_id: str, message: dict) -> None:
    try:
        event = json.loads(message["data"])
    except (TypeError, ValueError):
        return
    logger.debug("Call %s: control event %s", call_id, event.get("type"))


async def _acknowledge_stop(api: InternalApi, call_id: str, voice_session_id: str, handoff_id: str) -> None:
    """Best effort: the API also has a deadline that opens the line to the human if this never arrives."""
    try:
        await api.ai_stopped(call_id, voice_session_id, handoff_id)
    except InternalApiError as exc:
        logger.error("Call %s: could not acknowledge AI stop (%s); the API's deadline will open the line", call_id, exc)
