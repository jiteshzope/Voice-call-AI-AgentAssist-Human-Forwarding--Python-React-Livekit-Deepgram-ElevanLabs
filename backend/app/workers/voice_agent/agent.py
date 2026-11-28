"""LiveKit voice agent: one AgentSession per simulated phone call.

    python -m app.workers.voice_agent dev      # development (auto-reload)
    python -m app.workers.voice_agent start    # production
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import Callable
from typing import Any

from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    JobProcess,
    RunContext,
    StopResponse,
    TurnHandlingOptions,
    function_tool,
    llm,
)
from livekit.agents.voice import room_io

# Plugins must be imported (registered) on the main thread at module import, not lazily inside job threads.
from livekit.plugins import deepgram, elevenlabs, openai, silero

from app.config import VOICE_NEEDS, Settings, get_settings
from app.redis_client import make_async_redis
from app.services.livekit_service import customer_identity
from app.workers.voice_agent.api_client import InternalApi, InternalApiError
from app.workers.voice_agent.control import ControlCallbacks, run_call_control
from app.workers.voice_agent.prompts import (
    build_instructions,
    filler_line,
    greeting,
    hold_line,
    transfer_line,
)
from app.workers.voice_agent.tools import ReceptionistTools

logger = logging.getLogger("voiceai.agent")

HANDOVER_SPEECH_TIMEOUT_S = 4.0


class ReceptionistAgent(Agent):
    def __init__(
        self,
        instructions: str,
        tools: ReceptionistTools,
        chat_ctx: llm.ChatContext | None = None,
        language_hint: Callable[[], str | None] | None = None,
    ):
        super().__init__(instructions=instructions, chat_ctx=chat_ctx)
        self.tools_impl = tools
        self._language_hint = language_hint or (lambda: None)

    def _filler(self, context: RunContext) -> None:
        """Speak a short 'one moment' while a lookup runs, so the caller is not left in silence (not added to the
        LLM context)."""
        language = self.tools_impl.preferred_language or self._language_hint()
        with contextlib.suppress(Exception):
            context.session.say(filler_line(language), add_to_chat_ctx=False)

    @function_tool
    async def get_available_slots(self, context: RunContext, date: str) -> str:
        """Look up the free appointment slots on one specific day.

        Args:
            date: The day in YYYY-MM-DD format, resolved from what the caller said.
        """
        self._filler(context)
        return await self.tools_impl.get_available_slots(date)

    @function_tool
    async def get_next_available_slots(self, context: RunContext) -> str:
        """Find the earliest day that still has free appointment slots, with all free slots on that day."""
        self._filler(context)
        return await self.tools_impl.get_next_available_slots()

    @function_tool
    async def book_appointment(
        self,
        context: RunContext,
        slot_id: str,
        customer_name: str,
        customer_email: str,
        customer_phone: str,
        notes: str = "",
    ) -> str:
        """Book an appointment with the business owner in a free slot.

        Args:
            slot_id: The slot_id returned by a slot lookup.
            customer_name: The caller's full name.
            customer_email: The caller's email address, confirmed with them.
            customer_phone: The caller's phone number in international format, e.g. +49 151 2345678.
            notes: Optional short note about what the appointment is for.
        """
        return await self.tools_impl.book_appointment(slot_id, customer_name, customer_email, customer_phone, notes)

    @function_tool
    async def save_customer_details(
        self,
        context: RunContext,
        name: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        preferred_language: str | None = None,
        concern: str | None = None,
    ) -> str:
        """Store details about the caller as soon as you learn them.

        Args:
            name: The caller's name.
            email: The caller's email address.
            phone: The caller's phone number.
            preferred_language: ISO 639-1 code of the caller's confirmed preferred language (de, en, hi, es, ...).
            concern: One sentence describing why the caller is calling.
        """
        return await self.tools_impl.save_customer_details(name, email, phone, preferred_language, concern)

    @function_tool
    async def search_knowledge_base(self, context: RunContext, query: str) -> str:
        """Search the business's documents (prices, fees, policies, warranty, services) before answering.

        Args:
            query: The caller's question, rephrased as a search query.
        """
        self._filler(context)
        return await self.tools_impl.search_knowledge_base(query)

    @function_tool
    async def request_human_handoff(
        self,
        context: RunContext,
        reason: str,
        preferred_language: str,
        customer_concern: str,
    ) -> str:
        """Transfer the call to a human receptionist who speaks the caller's language.

        Args:
            reason: Why a human is needed, e.g. "caller asked for a person".
            preferred_language: ISO 639-1 code of the caller's preferred language (de, en, hi, es, ...).
            customer_concern: One English sentence summarising what the caller needs, for the receptionist.
        """
        result = await self.tools_impl.request_human_handoff(reason, preferred_language, customer_concern)
        if self.tools_impl.last_handoff_status in ("offered", "already_in_progress"):
            # Say the hold line ourselves instead of waiting for a second LLM round trip.
            context.session.say(hold_line(self.tools_impl.preferred_language or preferred_language))
            raise StopResponse()
        return result


class TranscriptRecorder:
    """Persists each finished user/agent turn in order (sequence numbers make retries idempotent)."""

    def __init__(self, api: InternalApi, call_id: str):
        self.api = api
        self.call_id = call_id
        self.seq = 0
        self.last_user_language: str | None = None
        self._queue: asyncio.Queue[tuple[int, str, str, str | None]] = asyncio.Queue()
        self._task = asyncio.create_task(self._drain())

    def on_transcribed(self, event: Any) -> None:
        language = getattr(event, "language", None)
        if getattr(event, "is_final", False) and language:
            self.last_user_language = str(language)[:2].lower()

    def on_item(self, event: Any) -> None:
        item = getattr(event, "item", None)
        role = getattr(item, "role", None)
        text = getattr(item, "text_content", None)
        if role not in ("user", "assistant") or not text:
            return
        speaker = "customer" if role == "user" else "agent"
        language = self.last_user_language if speaker == "customer" else None
        self._queue.put_nowait((self.seq, speaker, text, language))
        self.seq += 1

    async def _drain(self) -> None:
        while True:
            seq, speaker, text, language = await self._queue.get()
            try:
                await self.api.add_transcript(self.call_id, seq, speaker, text, language)  # retried by the client
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # one lost line must not stop the drain for the rest of the call
                logger.warning("transcript line %d dropped: %s", seq, exc)
            finally:
                self._queue.task_done()

    async def flush(self, wait_s: float = 3.0) -> None:
        """Wait until every queued turn has been *posted* (not merely dequeued), then stop the drainer."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._queue.join(), wait_s)
        self._task.cancel()


def build_session(settings: Settings, vad: Any) -> AgentSession:
    if settings.voice_llm_provider == "mock":
        from app.workers.voice_agent.scripted_llm import ScriptedLLM

        llm_impl: Any = ScriptedLLM()
    else:
        llm_impl = openai.LLM(
            model=settings.voice_llm_model,
            api_key=settings.secret("openai_api_key"),
            reasoning_effort=settings.voice_llm_reasoning_effort,
        )
    tts_kwargs: dict[str, Any] = {"model": "eleven_flash_v2_5", "api_key": settings.secret("eleven_api_key")}
    if settings.eleven_voice_id:
        tts_kwargs["voice_id"] = settings.eleven_voice_id
    return AgentSession(
        stt=deepgram.STT(model="nova-3", language="multi", api_key=settings.secret("deepgram_api_key")),
        llm=llm_impl,
        tts=elevenlabs.TTS(**tts_kwargs),
        vad=vad,
        max_tool_steps=4,
        # Start generating while the caller's final words are still being transcribed (lower reply latency).
        turn_handling=TurnHandlingOptions(preemptive_generation={"enabled": True}),
    )


def prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()


async def entrypoint(ctx: JobContext) -> None:
    settings = get_settings()
    metadata = json.loads(ctx.job.metadata or "{}")
    call_id = metadata.get("call_id")
    if not call_id:
        logger.error("Dispatched without call_id metadata; leaving room %s", ctx.room.name)
        return

    voice_session_id = uuid.uuid4().hex
    api = InternalApi(settings.internal_api_base_url, settings.secret("internal_api_token") or "")
    redis = make_async_redis(settings.redis_url)
    background: set[asyncio.Task] = set()  # keep references: a garbage-collected task silently disappears
    control_task: asyncio.Task | None = None
    recorder: TranscriptRecorder | None = None

    def spawn(coro, name: str) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        background.add(task)

        def done(t: asyncio.Task) -> None:
            background.discard(t)
            if not t.cancelled() and t.exception() is not None:
                logger.error("Call %s: background task %s failed", call_id, name, exc_info=t.exception())

        task.add_done_callback(done)
        return task

    async def cleanup(*_args) -> None:
        for task in (control_task, *background):
            if task is not None and not task.done():
                task.cancel()
        if recorder is not None:
            await recorder.flush()
        await api.aclose()
        await redis.aclose()

    ctx.add_shutdown_callback(cleanup)

    async def abort(reason: str) -> None:
        """Startup failed: never leave the caller ringing into silence. Best effort, then leave the room."""
        logger.error("Call %s: aborting the AI session (%s)", call_id, reason)
        with contextlib.suppress(Exception):
            await api.end_call(call_id, reason)
        ctx.shutdown(reason=reason)

    try:
        context = await api.context(call_id)
    except InternalApiError as exc:
        logger.error("Call %s: cannot load call context: %s", call_id, exc)
        await abort("agent_startup_failed")
        return
    tools = ReceptionistTools(api, call_id, context["business"]["id"])
    await ctx.connect()

    session = build_session(settings, ctx.proc.userdata.get("vad"))
    recorder = TranscriptRecorder(api, call_id)
    session.on("user_input_transcribed", recorder.on_transcribed)
    session.on("conversation_item_added", recorder.on_item)

    customer = customer_identity(call_id)

    async def hand_over(call: dict[str, str]) -> None:
        language = call.get("preferred_language") or tools.preferred_language
        with contextlib.suppress(Exception):
            handle = session.say(transfer_line(language), allow_interruptions=False)
            await asyncio.wait_for(handle.wait_for_playout(), HANDOVER_SPEECH_TIMEOUT_S)
        session.input.set_audio_enabled(False)
        session.output.set_audio_enabled(False)
        with contextlib.suppress(Exception):
            await session.interrupt(force=True)
        await recorder.flush()
        await session.aclose()

    async def handoff_failed(event: dict) -> None:
        session.generate_reply(
            instructions=(
                "No receptionist who speaks the caller's language is available right now. Apologise briefly in "
                "the caller's language and offer to book a callback appointment instead."
            )
        )

    async def call_ended(reason: str) -> None:
        await recorder.flush()
        ctx.shutdown(reason=reason)

    def on_participant_disconnected(participant: rtc.RemoteParticipant) -> None:
        if participant.identity != customer:
            return

        async def _end() -> None:
            with contextlib.suppress(InternalApiError):
                await api.end_call(call_id, "customer_disconnected")
            await recorder.flush()
            ctx.shutdown(reason="customer_disconnected")

        spawn(_end(), "end-on-customer-disconnect")

    ctx.room.on("participant_disconnected", on_participant_disconnected)

    registered = asyncio.Event()
    control_task = asyncio.create_task(
        run_call_control(
            redis, api, call_id, voice_session_id,
            ControlCallbacks(hand_over=hand_over, handoff_failed=handoff_failed, call_ended=call_ended),
            registered=registered,
        )
    )

    def on_control_done(task: asyncio.Task) -> None:
        if task.cancelled():
            return
        if task.exception() is not None:
            # Supervision is gone: better to drop the call than to keep an unsupervised AI on the line.
            logger.error("Call %s: control loop failed; leaving the call", call_id, exc_info=task.exception())
            spawn(abort("agent_control_failed"), "abort-on-control-failure")
            return
        outcome = task.result()
        if outcome == "handed_off":
            ctx.shutdown(reason="handed_off")  # the agent leaves; caller and receptionist stay in the room
        elif outcome in ("superseded", "lost"):
            # Another session owns the call, or its routing record is gone: this AI must not keep talking.
            logger.warning("Call %s: control loop ended with %s; leaving the room", call_id, outcome)
            spawn(call_ended(outcome), f"shutdown-on-{outcome}")

    control_task.add_done_callback(on_control_done)
    try:
        await asyncio.wait_for(registered.wait(), timeout=10)
    except TimeoutError:
        control_task.cancel()
        await abort("agent_startup_failed")
        return
    if control_task.done():  # registration raised (e.g. the call already ended): on_control_done handles it
        return

    await session.start(
        agent=ReceptionistAgent(
            build_instructions(context), tools, language_hint=lambda: recorder.last_user_language
        ),
        room=ctx.room,
        # Listen only to the caller, never to a receptionist who joins later; the room must outlive this session.
        room_options=room_io.RoomOptions(participant_identity=customer, delete_room_on_close=False),
    )
    session.say(greeting(context["business"]["name"]))


def build_server(settings: Settings | None = None) -> AgentServer:
    settings = settings or get_settings()
    settings.assert_production_ready(VOICE_NEEDS)
    server = AgentServer(
        ws_url=settings.livekit_url,
        api_key=settings.secret("livekit_api_key"),
        api_secret=settings.secret("livekit_api_secret"),
        setup_fnc=prewarm,
        num_idle_processes=settings.voice_idle_processes,
    )
    server.rtc_session(entrypoint, agent_name=settings.agent_name)
    return server
