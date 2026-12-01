"""AI → human handoff orchestration, safe across multiple FastAPI processes.

Redis holds the live routing state; every transition is an atomic Lua script keyed on the handoff id, so retries are
idempotent and racing processes cannot double-assign. Postgres keeps the durable record (status + call_events).

States: initiated → ai_active → offered → joining → human_connecting → human_active → ended
        offered/joining → ai_active on decline, timeout or failure.

Every waiting state has a deadline in the `handoff:deadlines` sorted set (written atomically with the transition that
starts the wait), so a crashed process can never leave a call waiting forever:
  offer   — the receptionist did not answer the ring            → next receptionist
  join    — accepted, but never arrived in the LiveKit room      → next receptionist
  aistop  — receptionist is in the room, the AI did not confirm  → force human_active (the AI job is presumed dead)
  rejoin  — a participant dropped out of the room (webhook)      → end the call unless they are back (grace period)
"""

from __future__ import annotations

import json
import logging
import random
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace
from redis.asyncio import Redis
from sqlalchemy import any_, literal, select

from app.models.calls import Call, CallState
from app.models.identity import Business, ReceptionistAssignment, ReceptionistProfile, User
from app.realtime.channels import busy_key, call_key, presence_key, voice_channel
from app.realtime.presence import notify_connection, notify_user
from app.services.calls import record_event
from app.telemetry import metrics as tm
from app.telemetry.context import with_trace

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("voiceai.handoff")

DEADLINES_KEY = "handoff:deadlines"
BUSY_SAFETY_TTL_S = 4 * 3600
AI_STOP_TIMEOUT_S = 15  # receptionist is in the room; the AI must confirm it stopped within this time
ACTIVE_HUMAN_STATES = (CallState.joining.value, CallState.human_connecting.value, CallState.human_active.value)
AI_PHASE_STATES = (
    CallState.initiated.value,
    CallState.ai_active.value,
    CallState.offered.value,
    CallState.joining.value,
)

KIND_OFFER = "offer"
KIND_JOIN = "join"
KIND_AI_STOP = "aistop"
KIND_REJOIN_RECEPTIONIST = "rejoin-receptionist"
KIND_REJOIN_AGENT = "rejoin-agent"


def tried_key(call_id: str) -> str:
    return f"handoff:tried:{call_id}"


def busy_value(call_id: str, handoff_id: str) -> str:
    return f"{call_id}:{handoff_id}"


def deadline_member(kind: str, call_id: str, handoff_id: str | None) -> str:
    return f"{kind}|{call_id}|{handoff_id or '-'}"


def parse_deadline_member(member: str) -> tuple[str, str, str | None]:
    kind, call_id, handoff_id = member.split("|", 2)
    return kind, call_id, None if handoff_id == "-" else handoff_id


# KEYS: presence, busy, call, deadlines
# ARGV: receptionist_id, handoff_id, deadline, busy_value, busy_ttl, deadline_member
# The deadline is registered in the same script as the claim, so a crash right after claiming cannot leave the
# receptionist reserved and the call "offered" forever.
CLAIM = """
if redis.call('HGET', KEYS[3], 'state') ~= 'ai_active' then return false end
local presence = redis.call('GET', KEYS[1])
if not presence then return false end
if redis.call('EXISTS', KEYS[2]) == 1 then return false end
redis.call('SET', KEYS[2], ARGV[4], 'EX', ARGV[5])
redis.call('HSET', KEYS[3], 'state', 'offered', 'receptionist_id', ARGV[1], 'handoff_id', ARGV[2],
           'offer_deadline', ARGV[3])
redis.call('ZADD', KEYS[4], ARGV[3], ARGV[6])
return presence
"""

# Generic guarded transition that also swaps the deadline it waits on.
# KEYS: call, deadlines  ARGV: from_state, to_state, receptionist_id, handoff_id, old_member, new_member, new_score
# Returns 1 = transitioned, 2 = already in to_state (idempotent retry), 0 = rejected.
TRANSITION = """
local state = redis.call('HGET', KEYS[1], 'state')
if redis.call('HGET', KEYS[1], 'receptionist_id') ~= ARGV[3] then return 0 end
if redis.call('HGET', KEYS[1], 'handoff_id') ~= ARGV[4] then return 0 end
if state == ARGV[2] then return 2 end
if state ~= ARGV[1] then return 0 end
redis.call('HSET', KEYS[1], 'state', ARGV[2])
redis.call('ZREM', KEYS[2], ARGV[5])
if ARGV[6] ~= '' then redis.call('ZADD', KEYS[2], ARGV[7], ARGV[6]) end
return 1
"""

# KEYS: call, deadlines  ARGV: voice_session_id, handoff_id, aistop_member
AI_STOPPED = """
local state = redis.call('HGET', KEYS[1], 'state')
if redis.call('HGET', KEYS[1], 'voice_session_id') ~= ARGV[1] then return 0 end
if redis.call('HGET', KEYS[1], 'handoff_id') ~= ARGV[2] then return 0 end
if state == 'human_active' then return 2 end
if state ~= 'human_connecting' then return 0 end
redis.call('HSET', KEYS[1], 'state', 'human_active')
redis.call('ZREM', KEYS[2], ARGV[3])
return 1
"""

# Same transition without the voice-session check: used when the AI job is known/presumed gone.
# KEYS: call, deadlines  ARGV: handoff_id, aistop_member
FORCE_HUMAN_ACTIVE = """
local state = redis.call('HGET', KEYS[1], 'state')
if redis.call('HGET', KEYS[1], 'handoff_id') ~= ARGV[1] then return 0 end
if state == 'human_active' then return 2 end
if state ~= 'human_connecting' then return 0 end
redis.call('HSET', KEYS[1], 'state', 'human_active')
redis.call('ZREM', KEYS[2], ARGV[2])
return 1
"""

# Return the call to the AI and free the receptionist — only for this exact handoff and allowed states.
# KEYS: call, busy, deadlines  ARGV: handoff_id, busy_value, allowed_states (space-separated), member1, member2
RELEASE = """
local state = redis.call('HGET', KEYS[1], 'state')
if redis.call('HGET', KEYS[1], 'handoff_id') ~= ARGV[1] then return 0 end
local allowed = false
for s in string.gmatch(ARGV[3], '%S+') do if s == state then allowed = true end end
if not allowed then return 0 end
redis.call('HSET', KEYS[1], 'state', 'ai_active')
redis.call('HDEL', KEYS[1], 'receptionist_id', 'handoff_id', 'offer_deadline', 'receptionist_in_room')
if redis.call('GET', KEYS[2]) == ARGV[2] then redis.call('DEL', KEYS[2]) end
redis.call('ZREM', KEYS[3], ARGV[4], ARGV[5])
return 1
"""

# KEYS: busy  ARGV: expected value
DELETE_IF_EQUALS = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""

# KEYS: call  ARGV: voice_session_id — register the AI session (only before any handoff started)
WORKER_READY = """
local state = redis.call('HGET', KEYS[1], 'state')
if not state or state == 'ended' then return 0 end
redis.call('HSET', KEYS[1], 'voice_session_id', ARGV[1])
if state == 'initiated' then redis.call('HSET', KEYS[1], 'state', 'ai_active') end
return 1
"""

# Record a failed handoff attempt in the hash so the voice session finds out even if the pub/sub message is lost.
# KEYS: call  ARGV: reason, failed_at
RECORD_FAILURE = """
if redis.call('HGET', KEYS[1], 'state') ~= 'ai_active' then return 0 end
redis.call('HSET', KEYS[1], 'handoff_failed_at', ARGV[2], 'handoff_failure', ARGV[1])
return 1
"""


@dataclass
class HandoffResult:
    status: str  # offered | no_receptionist_available | already_in_progress | ended
    reason: str | None = None
    receptionist_id: str | None = None
    handoff_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


def _now() -> datetime:
    return datetime.now(UTC)


class HandoffService:
    def __init__(self, app_state):
        self.state = app_state
        self.redis: Redis = app_state.redis
        self.settings = app_state.settings

    # ---------- helpers ----------

    async def _db_update(
        self, call_id: str, event: str | None, data: dict | None = None, *, completed_how: str | None = None, **fields
    ) -> None:
        """Mirror a Redis transition into Postgres. An ended call is never resurrected: Redis decides the live
        state atomically, so a late mirror of an earlier transition must not undo the terminal status.

        `completed_how` marks the transition to human_active and records how long the caller waited since the
        handoff was requested (the Call row holds `handoff_requested_at`)."""
        async with self.state.sessionmaker() as session:
            call = await session.get(Call, uuid.UUID(call_id), with_for_update=True)
            if call is None:
                return
            if completed_how is not None:
                tm.handoff_completed.add(1, {"how": completed_how})
                if call.handoff_requested_at is not None:
                    waited = (_now() - call.handoff_requested_at).total_seconds()
                    tm.handoff_time_to_human.record(waited, {"how": completed_how})
                    trace.get_current_span().set_attribute("handoff.time_to_human_s", waited)
            if call.status == CallState.ended.value:
                fields.pop("status", None)
                fields.pop("assigned_receptionist_id", None)
            for k, v in fields.items():
                setattr(call, k, v)
            if event is not None:
                await record_event(session, call.id, event, data or {})
            await session.commit()

    async def _candidates(self, business_id: str, language: str | None) -> tuple[list[str], bool]:
        """Receptionists assigned to the business who speak the language. Returns (ids, any_language_match)."""
        async with self.state.sessionmaker() as session:
            query = (
                select(User.id)
                .join(ReceptionistAssignment, ReceptionistAssignment.receptionist_id == User.id)
                .join(ReceptionistProfile, ReceptionistProfile.user_id == User.id)
                .where(ReceptionistAssignment.business_id == uuid.UUID(business_id), User.is_active.is_(True))
            )
            if language:
                query = query.where(literal(language) == any_(ReceptionistProfile.languages))
            ids = [str(r) for r in await session.scalars(query)]
        return ids, bool(ids)

    async def _business_name(self, business_id: str) -> str:
        async with self.state.sessionmaker() as session:
            return await session.scalar(select(Business.name).where(Business.id == uuid.UUID(business_id))) or ""

    async def _notify_voice(self, call: dict[str, str], payload: dict[str, Any]) -> None:
        if call.get("voice_session_id"):
            # with_trace: the voice session links its reaction to the API span that caused it.
            await self.redis.publish(voice_channel(call["voice_session_id"]), json.dumps(with_trace(payload)))

    async def _add_deadline(self, kind: str, call_id: str, handoff_id: str | None, in_seconds: float) -> None:
        await self.redis.zadd(DEADLINES_KEY, {deadline_member(kind, call_id, handoff_id): time.time() + in_seconds})

    # ---------- AI side ----------

    async def worker_ready(self, call_id: str, voice_session_id: str) -> bool:
        with tracer.start_as_current_span(
            "call.worker_ready", attributes={"call_id": call_id, "voice_session_id": voice_session_id}
        ) as span:
            ok = await self.redis.eval(WORKER_READY, 1, call_key(call_id), voice_session_id)
            span.set_attribute("call.registered", bool(ok))
            if ok:
                async with self.state.sessionmaker() as session:
                    call = await session.get(Call, uuid.UUID(call_id), with_for_update=True)
                    if call is not None and call.status == CallState.initiated.value:
                        call.status = CallState.ai_active.value
                        call.ai_connected_at = _now()
                        # "Call start → worker ready": the time the caller listened to ringing before the AI could
                        # possibly greet them.
                        latency = (call.ai_connected_at - call.started_at).total_seconds()
                        tm.call_ai_connect_latency.record(latency)
                        span.set_attribute("call.ai_connect_latency_s", latency)
                    await record_event(
                        session, uuid.UUID(call_id), "ai_connected", {"voice_session_id": voice_session_id}
                    )
                    await session.commit()
            return bool(ok)

    async def request_handoff(
        self, call_id: str, *, reason: str, preferred_language: str | None, customer_concern: str | None
    ) -> HandoffResult:
        with tracer.start_as_current_span(
            "handoff.request", attributes={"call_id": call_id, "handoff.preferred_language": preferred_language or ""}
        ) as span:
            result = await self._request_handoff(
                call_id, reason=reason, preferred_language=preferred_language, customer_concern=customer_concern
            )
            span.set_attribute("handoff.result", result.status)
            if result.handoff_id:
                span.set_attribute("handoff_id", result.handoff_id)
            if result.reason:
                span.set_attribute("handoff.failure_reason", result.reason)
            tm.handoff_requests.add(1, {"result": result.status})
            if result.status == "no_receptionist_available":  # nobody to ring at all; later exhaustion counts in _fail
                tm.handoff_failed.add(1, {"reason": result.reason or "none_available"})
            return result

    async def _request_handoff(
        self, call_id: str, *, reason: str, preferred_language: str | None, customer_concern: str | None
    ) -> HandoffResult:
        call = await self.redis.hgetall(call_key(call_id))
        if not call or call.get("state") == CallState.ended.value:
            return HandoffResult("ended")
        if call.get("state") in ("offered", "joining", "human_connecting", "human_active"):
            return HandoffResult("already_in_progress", receptionist_id=call.get("receptionist_id"))
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.hset(
                call_key(call_id),
                mapping={
                    "preferred_language": preferred_language or "",
                    "handoff_reason": reason or "",
                    "customer_concern": customer_concern or "",
                },
            )
            pipe.hdel(call_key(call_id), "handoff_failed_at", "handoff_failure")
            pipe.delete(tried_key(call_id))
            await pipe.execute()
        updates: dict[str, Any] = {
            "handoff_reason": reason,
            "customer_concern": customer_concern,
            "handoff_requested_at": _now(),
        }
        if preferred_language:
            updates["preferred_language"] = preferred_language
        await self._db_update(
            call_id, "handoff_requested", {"reason": reason, "preferred_language": preferred_language}, **updates
        )
        return await self.offer_next(call_id)

    async def offer_next(self, call_id: str) -> HandoffResult:
        with tracer.start_as_current_span("handoff.offer_next", attributes={"call_id": call_id}) as span:
            result = await self._offer_next(call_id, span)
            span.set_attribute("handoff.result", result.status)
            if result.handoff_id:
                span.set_attribute("handoff_id", result.handoff_id)
            if result.reason:
                span.set_attribute("handoff.failure_reason", result.reason)
            return result

    async def _offer_next(self, call_id: str, span: trace.Span) -> HandoffResult:
        call = await self.redis.hgetall(call_key(call_id))
        if not call or call.get("state") != CallState.ai_active.value:
            return HandoffResult("already_in_progress" if call else "ended")
        language = call.get("preferred_language") or None
        candidates, any_match = await self._candidates(call["business_id"], language)
        tried = await self.redis.smembers(tried_key(call_id))
        remaining = [c for c in candidates if c not in tried]
        random.shuffle(remaining)  # spread load across equally suitable receptionists
        span.set_attributes(
            {
                "handoff.preferred_language": language or "",
                "handoff.candidates": len(candidates),
                "handoff.already_tried": len(tried),
            }
        )

        handoff_id = uuid.uuid4().hex
        deadline = time.time() + self.settings.handoff_offer_timeout_s
        for receptionist_id in remaining:
            presence_json = await self.redis.eval(
                CLAIM,
                4,
                presence_key(receptionist_id),
                busy_key(receptionist_id),
                call_key(call_id),
                DEADLINES_KEY,
                receptionist_id,
                handoff_id,
                f"{deadline:.3f}",
                busy_value(call_id, handoff_id),
                BUSY_SAFETY_TTL_S,
                deadline_member(KIND_OFFER, call_id, handoff_id),
            )
            if not presence_json:
                continue
            route = json.loads(presence_json)
            payload = {
                "type": "handoff.offered",
                "call_id": call_id,
                "handoff_id": handoff_id,
                "business_id": call["business_id"],
                "business_name": await self._business_name(call["business_id"]),
                "preferred_language": language,
                "customer_concern": call.get("customer_concern") or None,
                "reason": call.get("handoff_reason") or None,
                "customer_phone_number": call.get("customer_phone_number"),
                "offer_expires_at": datetime.fromtimestamp(deadline, UTC).isoformat(),
            }
            await notify_connection(self.redis, route["process_id"], route["connection_id"], payload)
            await self._db_update(
                call_id,
                "handoff_offered",
                {"receptionist_id": receptionist_id, "handoff_id": handoff_id},
                status=CallState.offered.value,
            )
            return HandoffResult("offered", receptionist_id=receptionist_id, handoff_id=handoff_id)

        reason = "no_language_match" if not any_match else "none_online_for_language"
        return HandoffResult("no_receptionist_available", reason=reason)

    async def _fail(self, call_id: str, reason: str) -> None:
        tm.handoff_failed.add(1, {"reason": reason})
        # Stored in the hash first: the voice session's reconcile loop reads it even if the pub/sub message is lost.
        await self.redis.eval(RECORD_FAILURE, 1, call_key(call_id), reason, f"{time.time():.3f}")
        call = await self.redis.hgetall(call_key(call_id))
        await self._db_update(call_id, "handoff_failed", {"reason": reason}, status=CallState.ai_active.value)
        await self._notify_voice(call, {"type": "handoff.failed", "call_id": call_id, "reason": reason})

    async def _release_and_continue(
        self, call_id: str, handoff_id: str, receptionist_id: str, reason: str, allowed_states: str
    ) -> bool:
        before = await self.redis.hgetall(call_key(call_id))  # RELEASE clears the deadline the timing needs
        released = await self.redis.eval(
            RELEASE,
            3,
            call_key(call_id),
            busy_key(receptionist_id),
            DEADLINES_KEY,
            handoff_id,
            busy_value(call_id, handoff_id),
            allowed_states,
            deadline_member(KIND_OFFER, call_id, handoff_id),
            deadline_member(KIND_JOIN, call_id, handoff_id),
        )
        if not released:
            return False
        tm.handoff_offers.add(1, {"outcome": reason})  # declined | timeout | join_timeout
        if reason in ("declined", "timeout"):
            self._record_offer_response(before, reason)
        await self.redis.sadd(tried_key(call_id), receptionist_id)
        await self.redis.expire(tried_key(call_id), 3600)
        await self._db_update(
            call_id,
            f"handoff_{reason}",
            {"receptionist_id": receptionist_id, "handoff_id": handoff_id},
            status=CallState.ai_active.value,
            assigned_receptionist_id=None,
        )
        await notify_user(
            self.redis,
            receptionist_id,
            {"type": "handoff.cancelled", "call_id": call_id, "handoff_id": handoff_id, "reason": reason},
        )
        result = await self.offer_next(call_id)
        if result.status == "no_receptionist_available":
            await self._fail(call_id, result.reason or "none_available")
        return True

    def _record_offer_response(self, call: dict[str, str], outcome: str) -> None:
        """Time since this receptionist's browser was rung (the deadline minus the ring time)."""
        try:
            rung_at = float(call["offer_deadline"]) - self.settings.handoff_offer_timeout_s
        except (KeyError, ValueError):
            return
        tm.handoff_offer_response.record(max(0.0, time.time() - rung_at), {"outcome": outcome})

    async def decline(self, call_id: str, handoff_id: str, receptionist_id: str) -> bool:
        with tracer.start_as_current_span(
            "handoff.decline", attributes={"call_id": call_id, "handoff_id": handoff_id}
        ) as span:
            released = await self._release_and_continue(
                call_id, handoff_id, receptionist_id, "declined", "offered joining"
            )
            span.set_attribute("handoff.transition_result", int(released))
            if not released:
                tm.handoff_rejected.add(1, {"transition": "decline"})
            return released

    async def expire_offer(self, call_id: str, handoff_id: str) -> bool:
        call = await self.redis.hgetall(call_key(call_id))
        if call.get("handoff_id") != handoff_id or not call.get("receptionist_id"):
            return False
        # Only an unanswered offer times out; an accepted (joining) one is not taken away.
        return await self._release_and_continue(call_id, handoff_id, call["receptionist_id"], "timeout", "offered")

    async def expire_join(self, call_id: str, handoff_id: str) -> bool:
        """The receptionist accepted but never arrived in the room: ring the next one."""
        call = await self.redis.hgetall(call_key(call_id))
        if call.get("handoff_id") != handoff_id or not call.get("receptionist_id"):
            return False
        return await self._release_and_continue(call_id, handoff_id, call["receptionist_id"], "join_timeout", "joining")

    async def force_human_active(self, call_id: str, handoff_id: str, reason: str) -> int:
        """The receptionist is in the room but the AI never confirmed it stopped (its job is gone or hung): open the
        line to the human anyway. The receptionist's microphone opens on `call.human_active`."""
        result = await self.redis.eval(
            FORCE_HUMAN_ACTIVE,
            2,
            call_key(call_id),
            DEADLINES_KEY,
            handoff_id,
            deadline_member(KIND_AI_STOP, call_id, handoff_id),
        )
        if result == 1:
            logger.warning("Call %s forced to human_active (%s)", call_id, reason)
            call = await self.redis.hgetall(call_key(call_id))
            await self._db_update(
                call_id,
                "human_active",
                {"receptionist_id": call.get("receptionist_id"), "forced": reason},
                completed_how=f"forced:{reason}",
                status=CallState.human_active.value,
                human_connected_at=_now(),
            )
            if call.get("receptionist_id"):
                await notify_user(
                    self.redis,
                    call["receptionist_id"],
                    {"type": "call.human_active", "call_id": call_id, "handoff_id": handoff_id},
                )
        return int(result)

    # ---------- participant departures (LiveKit webhooks) ----------

    async def participant_left(self, call_id: str, role: str, identity: str) -> None:
        """`role` is customer | receptionist | agent. Departures are judged against the live state; a participant
        who is only reconnecting (page reload) gets a grace period before the call is ended."""
        call = await self.redis.hgetall(call_key(call_id))
        state = call.get("state")
        if not state or state == CallState.ended.value:
            return
        grace = self.settings.participant_rejoin_grace_s
        if role == "receptionist":
            if call.get("receptionist_in_room") == identity:
                await self.redis.hdel(call_key(call_id), "receptionist_in_room")
            if state in ACTIVE_HUMAN_STATES:
                await self._add_deadline(KIND_REJOIN_RECEPTIONIST, call_id, call.get("handoff_id"), grace)
        elif role == "agent":
            if call.get("agent_in_room") == identity:
                await self.redis.hdel(call_key(call_id), "agent_in_room")
            if state == CallState.human_connecting.value and call.get("handoff_id"):
                await self.force_human_active(call_id, call["handoff_id"], "agent_left_room")
            elif state in AI_PHASE_STATES:
                await self._add_deadline(KIND_REJOIN_AGENT, call_id, call.get("handoff_id"), grace)

    async def participant_joined(self, call_id: str, role: str, identity: str) -> None:
        if role in ("receptionist", "agent"):
            await self.redis.hset(call_key(call_id), f"{role}_in_room", identity)

    async def expire_rejoin(self, kind: str, call_id: str, handoff_id: str | None) -> str | None:
        """Grace period over: end the call if the participant is still missing. Returns the end reason used."""
        from app.services.calls import end_call

        call = await self.redis.hgetall(call_key(call_id))
        state = call.get("state")
        if not state or state == CallState.ended.value:
            return None
        if kind == KIND_REJOIN_RECEPTIONIST:
            still_waiting = state in ACTIVE_HUMAN_STATES and call.get("handoff_id") == handoff_id
            if not still_waiting or call.get("receptionist_in_room"):
                return None
            reason = "receptionist_disconnected"
        else:
            if state not in AI_PHASE_STATES or call.get("agent_in_room"):
                return None
            reason = "agent_disconnected"
        logger.warning("Call %s ended: %s did not rejoin within the grace period", call_id, kind)
        await end_call(self.state, uuid.UUID(call_id), reason)
        return reason

    # ---------- sweeper ----------

    async def sweep_expired(self) -> int:
        """Run by every FastAPI process; ZREM decides which process handles each expired deadline."""
        handled = 0
        for member in await self.redis.zrangebyscore(DEADLINES_KEY, "-inf", time.time(), start=0, num=20):
            if await self.redis.zrem(DEADLINES_KEY, member) != 1:
                continue
            kind, call_id, handoff_id = parse_deadline_member(member)
            with tracer.start_as_current_span(
                "handoff.sweep",
                attributes={"deadline.kind": kind, "call_id": call_id, "handoff_id": handoff_id or ""},
            ) as span:
                try:
                    if kind == KIND_OFFER and handoff_id:
                        done = await self.expire_offer(call_id, handoff_id)
                    elif kind == KIND_JOIN and handoff_id:
                        done = await self.expire_join(call_id, handoff_id)
                    elif kind == KIND_AI_STOP and handoff_id:
                        done = await self.force_human_active(call_id, handoff_id, "ai_stop_timeout") == 1
                    elif kind in (KIND_REJOIN_RECEPTIONIST, KIND_REJOIN_AGENT):
                        done = await self.expire_rejoin(kind, call_id, handoff_id) is not None
                    else:
                        logger.warning("Unknown deadline member %s", member)
                        done = False
                    span.set_attribute("deadline.acted", bool(done))
                    tm.handoff_deadlines_expired.add(1, {"kind": kind, "acted": bool(done)})
                    handled += int(bool(done))
                except Exception as exc:
                    span.record_exception(exc)
                    span.set_status(trace.StatusCode.ERROR, "deadline handler failed")
                    logger.exception("Failed to handle expired deadline %s", member)
        return handled

    # ---------- receptionist side ----------

    async def accept(self, call_id: str, handoff_id: str, receptionist_id: str) -> int:
        with tracer.start_as_current_span(
            "handoff.accept", attributes={"call_id": call_id, "handoff_id": handoff_id}
        ) as span:
            result = await self._accept(call_id, handoff_id, receptionist_id)
            span.set_attribute("handoff.transition_result", result)
            if result == 0:
                tm.handoff_rejected.add(1, {"transition": "accept"})
            return result

    async def _accept(self, call_id: str, handoff_id: str, receptionist_id: str) -> int:
        result = await self.redis.eval(
            TRANSITION,
            2,
            call_key(call_id),
            DEADLINES_KEY,
            "offered",
            "joining",
            receptionist_id,
            handoff_id,
            deadline_member(KIND_OFFER, call_id, handoff_id),
            deadline_member(KIND_JOIN, call_id, handoff_id),
            f"{time.time() + self.settings.handoff_join_timeout_s:.3f}",
        )
        if result == 1:
            tm.handoff_offers.add(1, {"outcome": "accepted"})
            self._record_offer_response(await self.redis.hgetall(call_key(call_id)), "accepted")
        if result in (1, 2):
            # On an idempotent retry the Postgres mirror is written again: the first attempt may have failed after
            # the Redis transition, and `complete` relies on assigned_receptionist_id.
            await self._db_update(
                call_id,
                "handoff_accepted" if result == 1 else None,
                {"receptionist_id": receptionist_id},
                status=CallState.joining.value,
                assigned_receptionist_id=uuid.UUID(receptionist_id),
            )
        return int(result)

    async def receptionist_ready(self, call_id: str, handoff_id: str, receptionist_id: str) -> int:
        with tracer.start_as_current_span(
            "handoff.receptionist_ready", attributes={"call_id": call_id, "handoff_id": handoff_id}
        ) as span:
            result = await self._receptionist_ready(call_id, handoff_id, receptionist_id)
            span.set_attribute("handoff.transition_result", result)
            if result == 0:
                tm.handoff_rejected.add(1, {"transition": "receptionist_ready"})
            return result

    async def _receptionist_ready(self, call_id: str, handoff_id: str, receptionist_id: str) -> int:
        result = await self.redis.eval(
            TRANSITION,
            2,
            call_key(call_id),
            DEADLINES_KEY,
            "joining",
            "human_connecting",
            receptionist_id,
            handoff_id,
            deadline_member(KIND_JOIN, call_id, handoff_id),
            deadline_member(KIND_AI_STOP, call_id, handoff_id),
            f"{time.time() + AI_STOP_TIMEOUT_S:.3f}",
        )
        if result in (1, 2):
            call = await self.redis.hgetall(call_key(call_id))
            if result == 1:
                await self._db_update(
                    call_id,
                    "receptionist_joined",
                    {"receptionist_id": receptionist_id},
                    status=CallState.human_connecting.value,
                )
            if not getattr(self.state, "drop_ready_publish", False):  # test hook: simulate a lost pub/sub message
                await self._notify_voice(
                    call, {"type": "receptionist.ready", "call_id": call_id, "handoff_id": handoff_id}
                )
        return int(result)

    async def ai_stopped(self, call_id: str, voice_session_id: str, handoff_id: str) -> int:
        with tracer.start_as_current_span(
            "handoff.ai_stopped",
            attributes={"call_id": call_id, "handoff_id": handoff_id, "voice_session_id": voice_session_id},
        ) as span:
            result = await self._ai_stopped(call_id, voice_session_id, handoff_id)
            span.set_attribute("handoff.transition_result", result)
            if result == 0:
                tm.handoff_rejected.add(1, {"transition": "ai_stopped"})
            return result

    async def _ai_stopped(self, call_id: str, voice_session_id: str, handoff_id: str) -> int:
        result = await self.redis.eval(
            AI_STOPPED,
            2,
            call_key(call_id),
            DEADLINES_KEY,
            voice_session_id,
            handoff_id,
            deadline_member(KIND_AI_STOP, call_id, handoff_id),
        )
        if result == 1:
            call = await self.redis.hgetall(call_key(call_id))
            await self._db_update(
                call_id,
                "human_active",
                {"receptionist_id": call.get("receptionist_id")},
                completed_how="ai_stopped",
                status=CallState.human_active.value,
                human_connected_at=_now(),
            )
            await notify_user(
                self.redis,
                call["receptionist_id"],
                {"type": "call.human_active", "call_id": call_id, "handoff_id": handoff_id},
            )
        return int(result)

    async def on_call_ended(self, call_id: str, snapshot: dict[str, str], reason: str) -> None:
        receptionist_id, handoff_id = snapshot.get("receptionist_id"), snapshot.get("handoff_id")
        if receptionist_id and handoff_id:
            await self.redis.eval(DELETE_IF_EQUALS, 1, busy_key(receptionist_id), busy_value(call_id, handoff_id))
            await self.redis.zrem(
                DEADLINES_KEY,
                deadline_member(KIND_OFFER, call_id, handoff_id),
                deadline_member(KIND_JOIN, call_id, handoff_id),
                deadline_member(KIND_AI_STOP, call_id, handoff_id),
            )
            await notify_user(self.redis, receptionist_id, {"type": "call.ended", "call_id": call_id, "reason": reason})
        await self._notify_voice(snapshot, {"type": "call.ended", "call_id": call_id, "reason": reason})


async def call_end_hook(app_state, call_id: uuid.UUID, snapshot: dict[str, str], reason: str) -> None:
    await HandoffService(app_state).on_call_ended(str(call_id), snapshot, reason)
