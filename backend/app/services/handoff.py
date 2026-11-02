"""AI → human handoff orchestration, safe across multiple FastAPI processes.

Redis holds the live routing state; every transition is an atomic Lua script keyed on the handoff id, so retries are
idempotent and racing processes cannot double-assign. Postgres keeps the durable record (status + call_events).

States: initiated → ai_active → offered → joining → human_connecting → human_active → ended
        offered/joining → ai_active on decline, timeout or failure.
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

from redis.asyncio import Redis
from sqlalchemy import any_, literal, select

from app.models.calls import Call, CallState
from app.models.identity import Business, ReceptionistAssignment, ReceptionistProfile, User
from app.realtime.channels import busy_key, call_key, presence_key, voice_channel
from app.realtime.presence import notify_connection, notify_user
from app.services.calls import record_event

logger = logging.getLogger(__name__)

DEADLINES_KEY = "handoff:deadlines"
BUSY_SAFETY_TTL_S = 4 * 3600


def tried_key(call_id: str) -> str:
    return f"handoff:tried:{call_id}"


def busy_value(call_id: str, handoff_id: str) -> str:
    return f"{call_id}:{handoff_id}"


# KEYS: presence, busy, call   ARGV: receptionist_id, handoff_id, deadline, busy_value, busy_ttl
CLAIM = """
if redis.call('HGET', KEYS[3], 'state') ~= 'ai_active' then return false end
local presence = redis.call('GET', KEYS[1])
if not presence then return false end
if redis.call('EXISTS', KEYS[2]) == 1 then return false end
redis.call('SET', KEYS[2], ARGV[4], 'EX', ARGV[5])
redis.call('HSET', KEYS[3], 'state', 'offered', 'receptionist_id', ARGV[1], 'handoff_id', ARGV[2],
           'offer_deadline', ARGV[3])
return presence
"""

# Generic guarded transition. KEYS: call  ARGV: from_state, to_state, receptionist_id, handoff_id
# Returns 1 = transitioned, 2 = already in to_state (idempotent retry), 0 = rejected.
TRANSITION = """
local state = redis.call('HGET', KEYS[1], 'state')
if redis.call('HGET', KEYS[1], 'receptionist_id') ~= ARGV[3] then return 0 end
if redis.call('HGET', KEYS[1], 'handoff_id') ~= ARGV[4] then return 0 end
if state == ARGV[2] then return 2 end
if state ~= ARGV[1] then return 0 end
redis.call('HSET', KEYS[1], 'state', ARGV[2])
return 1
"""

# KEYS: call  ARGV: voice_session_id, handoff_id
AI_STOPPED = """
local state = redis.call('HGET', KEYS[1], 'state')
if redis.call('HGET', KEYS[1], 'voice_session_id') ~= ARGV[1] then return 0 end
if redis.call('HGET', KEYS[1], 'handoff_id') ~= ARGV[2] then return 0 end
if state == 'human_active' then return 2 end
if state ~= 'human_connecting' then return 0 end
redis.call('HSET', KEYS[1], 'state', 'human_active')
return 1
"""

# Return the call to the AI and free the receptionist — only for this exact handoff and allowed states.
# KEYS: call, busy  ARGV: handoff_id, busy_value, allowed_states (space-separated)
RELEASE = """
local state = redis.call('HGET', KEYS[1], 'state')
if redis.call('HGET', KEYS[1], 'handoff_id') ~= ARGV[1] then return 0 end
local allowed = false
for s in string.gmatch(ARGV[3], '%S+') do if s == state then allowed = true end end
if not allowed then return 0 end
redis.call('HSET', KEYS[1], 'state', 'ai_active')
redis.call('HDEL', KEYS[1], 'receptionist_id', 'handoff_id', 'offer_deadline')
if redis.call('GET', KEYS[2]) == ARGV[2] then redis.call('DEL', KEYS[2]) end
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

    async def _db_update(self, call_id: str, event: str, data: dict | None = None, **fields) -> None:
        async with self.state.sessionmaker() as session:
            call = await session.get(Call, uuid.UUID(call_id))
            if call is None:
                return
            for k, v in fields.items():
                setattr(call, k, v)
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
            await self.redis.publish(voice_channel(call["voice_session_id"]), json.dumps(payload))

    # ---------- AI side ----------

    async def worker_ready(self, call_id: str, voice_session_id: str) -> bool:
        ok = await self.redis.eval(WORKER_READY, 1, call_key(call_id), voice_session_id)
        if ok:
            async with self.state.sessionmaker() as session:
                call = await session.get(Call, uuid.UUID(call_id))
                if call is not None and call.status == CallState.initiated.value:
                    call.status = CallState.ai_active.value
                    call.ai_connected_at = _now()
                await record_event(session, uuid.UUID(call_id), "ai_connected", {"voice_session_id": voice_session_id})
                await session.commit()
        return bool(ok)

    async def request_handoff(
        self, call_id: str, *, reason: str, preferred_language: str | None, customer_concern: str | None
    ) -> HandoffResult:
        call = await self.redis.hgetall(call_key(call_id))
        if not call or call.get("state") == CallState.ended.value:
            return HandoffResult("ended")
        if call.get("state") in ("offered", "joining", "human_connecting", "human_active"):
            return HandoffResult("already_in_progress", receptionist_id=call.get("receptionist_id"))
        await self.redis.hset(
            call_key(call_id),
            mapping={
                "preferred_language": preferred_language or "",
                "handoff_reason": reason or "",
                "customer_concern": customer_concern or "",
            },
        )
        await self.redis.delete(tried_key(call_id))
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
        call = await self.redis.hgetall(call_key(call_id))
        if not call or call.get("state") != CallState.ai_active.value:
            return HandoffResult("already_in_progress" if call else "ended")
        language = call.get("preferred_language") or None
        candidates, any_match = await self._candidates(call["business_id"], language)
        tried = await self.redis.smembers(tried_key(call_id))
        remaining = [c for c in candidates if c not in tried]
        random.shuffle(remaining)  # spread load across equally suitable receptionists

        handoff_id = uuid.uuid4().hex
        deadline = time.time() + self.settings.handoff_offer_timeout_s
        for receptionist_id in remaining:
            presence_json = await self.redis.eval(
                CLAIM,
                3,
                presence_key(receptionist_id),
                busy_key(receptionist_id),
                call_key(call_id),
                receptionist_id,
                handoff_id,
                f"{deadline:.3f}",
                busy_value(call_id, handoff_id),
                BUSY_SAFETY_TTL_S,
            )
            if not presence_json:
                continue
            route = json.loads(presence_json)
            await self.redis.zadd(DEADLINES_KEY, {f"{call_id}|{handoff_id}": deadline})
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
        call = await self.redis.hgetall(call_key(call_id))
        await self._db_update(call_id, "handoff_failed", {"reason": reason}, status=CallState.ai_active.value)
        await self._notify_voice(call, {"type": "handoff.failed", "call_id": call_id, "reason": reason})

    async def _release_and_continue(
        self, call_id: str, handoff_id: str, receptionist_id: str, reason: str, allowed_states: str
    ) -> bool:
        released = await self.redis.eval(
            RELEASE,
            2,
            call_key(call_id),
            busy_key(receptionist_id),
            handoff_id,
            busy_value(call_id, handoff_id),
            allowed_states,
        )
        if not released:
            return False
        await self.redis.zrem(DEADLINES_KEY, f"{call_id}|{handoff_id}")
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

    async def decline(self, call_id: str, handoff_id: str, receptionist_id: str) -> bool:
        return await self._release_and_continue(call_id, handoff_id, receptionist_id, "declined", "offered joining")

    async def expire_offer(self, call_id: str, handoff_id: str) -> bool:
        call = await self.redis.hgetall(call_key(call_id))
        if call.get("handoff_id") != handoff_id or not call.get("receptionist_id"):
            return False
        # Only an unanswered offer times out; an accepted (joining) one is not taken away.
        return await self._release_and_continue(call_id, handoff_id, call["receptionist_id"], "timeout", "offered")

    async def sweep_expired(self) -> int:
        """Run by every FastAPI process; ZREM decides which process handles each expired offer."""
        handled = 0
        for member in await self.redis.zrangebyscore(DEADLINES_KEY, "-inf", time.time(), start=0, num=20):
            if await self.redis.zrem(DEADLINES_KEY, member) != 1:
                continue
            call_id, handoff_id = member.split("|", 1)
            try:
                if await self.expire_offer(call_id, handoff_id):
                    handled += 1
            except Exception:
                logger.exception("Failed to expire offer %s", member)
        return handled

    # ---------- receptionist side ----------

    async def accept(self, call_id: str, handoff_id: str, receptionist_id: str) -> int:
        result = await self.redis.eval(
            TRANSITION, 1, call_key(call_id), "offered", "joining", receptionist_id, handoff_id
        )
        if result == 1:
            await self.redis.zrem(DEADLINES_KEY, f"{call_id}|{handoff_id}")
            await self._db_update(
                call_id,
                "handoff_accepted",
                {"receptionist_id": receptionist_id},
                status=CallState.joining.value,
                assigned_receptionist_id=uuid.UUID(receptionist_id),
            )
        return int(result)

    async def receptionist_ready(self, call_id: str, handoff_id: str, receptionist_id: str) -> int:
        result = await self.redis.eval(
            TRANSITION, 1, call_key(call_id), "joining", "human_connecting", receptionist_id, handoff_id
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
        result = await self.redis.eval(AI_STOPPED, 1, call_key(call_id), voice_session_id, handoff_id)
        if result == 1:
            call = await self.redis.hgetall(call_key(call_id))
            await self._db_update(
                call_id,
                "human_active",
                {"receptionist_id": call.get("receptionist_id")},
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
            await self.redis.zrem(DEADLINES_KEY, f"{call_id}|{handoff_id}")
            await notify_user(self.redis, receptionist_id, {"type": "call.ended", "call_id": call_id, "reason": reason})
        await self._notify_voice(snapshot, {"type": "call.ended", "call_id": call_id, "reason": reason})


async def call_end_hook(app_state, call_id: uuid.UUID, snapshot: dict[str, str], reason: str) -> None:
    await HandoffService(app_state).on_call_ended(str(call_id), snapshot, reason)
