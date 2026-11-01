# F10 — LiveKit voice agent

## Goal
A Python LiveKit Agents worker answers each simulated call as the business's receptionist: it listens (Deepgram),
thinks and uses tools (LLM), speaks (ElevenLabs), detects and confirms the caller's language, collects contact
details, answers from the knowledge base, offers and books appointments, and can request a human handoff.

## Scope
**In:** worker process (`python -m app.workers.voice_agent dev|start`), session wiring, prompts, tools, internal API
endpoints the tools use, worker registration (voice session id), transcript persistence, customer-disconnect
handling, scripted mock LLM for cheap runs.
**Out:** the handoff orchestration after the request (F11).

## Specification
- Worker registers with `agent_name=AGENT_NAME` (explicit dispatch only). Per job: read `call_id` from dispatch
  metadata; `voice_session_id = uuid4().hex`; subscribe Redis `voice:{voice_session_id}`; then
  `POST /internal/calls/{id}/worker-ready {voice_session_id}` → Redis `call:{id}` gets `voice_session_id`,
  `state=ai_active`; Postgres call `status=ai_active`, `ai_connected_at`.
- `GET /internal/calls/{id}/context` → business profile (name, description, services, opening hours, address,
  timezone, customer languages), caller number, today's date in the business timezone.
- Session: STT `deepgram.STT(model="nova-3", language="multi")`; LLM `openai.LLM(model=VOICE_LLM_MODEL
  (gpt-5-nano), reasoning_effort="minimal")` or the scripted mock; TTS `elevenlabs.TTS(model="eleven_flash_v2_5",
  voice_id=ELEVEN_VOICE_ID)`; Silero VAD; preemptive generation off; noise cancellation not required.
- Instructions (system prompt) include the business context and rules: greet as "<Business>, …" in German with a short
  English offer; respond in the caller's language; once the caller's language is clear, ask "Is <language> your
  preferred language?" and store it via `save_customer_details`; collect name, phone (confirm caller ID), email for
  bookings; never invent facts — use `search_knowledge_base`; keep replies short and speakable (no markdown, spell
  times naturally).
- Tools (each calls `/internal/*` with `X-Internal-Token`; errors return a short speakable failure message, never a
  stack trace):
  - `get_available_slots(date: YYYY-MM-DD)` → available slots that day.
  - `get_next_available_slots()` → the earliest date with available slots and its slots.
  - `book_appointment(slot_id, customer_name, customer_email, customer_phone, notes?)` → booking (booked_by_type `ai`,
    call_id set) via the shared booking service; slot taken → tells the caller and offers alternatives.
  - `save_customer_details(name?, email?, phone?, preferred_language?, concern?)` → updates the call row.
  - `search_knowledge_base(query)` → top passages from F08 (rerank off for latency).
  - `request_human_handoff(reason, preferred_language, customer_concern)` → `POST /internal/calls/{id}/request-handoff`
    (orchestrated in F11); returns `offered|queued|no_receptionist_available` and the agent tells the caller to hold or
    offers a callback appointment.
- Transcript: every finalized user utterance and agent message is posted to
  `/internal/calls/{id}/transcript {speaker, text, language?}` with a monotonically increasing `seq` (idempotent on
  seq).
- If the customer participant disconnects while the AI is active → `POST /internal/calls/{id}/end
  {reason:"customer_disconnected"}`.
- `VOICE_LLM_PROVIDER=mock`: a scripted LLM that greets, detects keywords (EN/DE/HI/ES) for "human/Mensch/insaan/humano",
  "appointment/Termin/…", "price/Preis/…" and emits the corresponding tool calls — used for cheap pipeline tests.
- All `/internal/*` endpoints require `X-Internal-Token` (constant-time compare) → 401 otherwise.

## Test plan
- Unit: tool functions with `respx`-mocked internal API (success, slot taken, network error → speakable message);
  prompt builder includes business facts and language rules; scripted mock LLM decisions.
- Agent behaviour (LiveKit Agents text-mode testing harness with a fake LLM / scripted LLM): greeting; appointment
  request → `get_next_available_slots` call; handoff request → `request_human_handoff` with language.
- API: internal endpoints auth; worker-ready updates Redis + DB; transcript idempotency; booking via internal endpoint
  sets `booked_by_type=ai` and call_id; end endpoint.
- Live (marker `live`, real `gpt-5-nano`, text mode): (a) "Do you have an appointment tomorrow?" → slots tool called
  with tomorrow's date; (b) "I want to speak to a person, I speak English" → handoff tool called with
  `preferred_language="en"`; (c) "Was kostet ein Notdienst?" → knowledge tool called and reply in German.
- Live voice smoke (marker `livekit`): worker running + a scripted caller participant publishes a TTS utterance; agent
  transcript entries for both speakers are persisted.

## Acceptance criteria
- AC-10.1 The worker registers under `AGENT_NAME`, is dispatched into a started call's room, and registers its
  `voice_session_id` (Redis `call:{id}` shows it with `state=ai_active`; DB status `ai_active`).
- AC-10.2 The agent greets with the business name, in German with an English offer, using the business context
  fetched from the internal API.
- AC-10.3 Each of the six tools calls its internal endpoint and returns a speakable result; booking via the agent
  creates a booking with `booked_by_type=ai` linked to the call; a taken slot yields an alternative offer, not a
  crash.
- AC-10.4 Preferred language and customer details saved through `save_customer_details` appear on the call record.
- AC-10.5 User and agent turns are persisted in order to `call_transcript_entries`; duplicate posts with the same seq
  do not duplicate rows.
- AC-10.6 Internal endpoints reject missing/invalid internal tokens with 401.
- AC-10.7 The three live text-mode scenarios with real `gpt-5-nano` call the expected tools with correct arguments.
- AC-10.8 The live voice smoke test shows real speech → transcript (Deepgram) and agent speech (ElevenLabs) in a real
  LiveKit room.
