# F11 — Handoff orchestration (language-aware, atomic, acknowledged)

## Goal
Move a live call from the AI to an available, unoccupied receptionist who is assigned to the business and speaks the
caller's preferred language — safely across multiple FastAPI processes — and stop the AI only after the human is
actually in the room.

## Scope
**In:** request-handoff, candidate selection, Lua claim, offer delivery, offer timeout sweeper, accept/decline,
receptionist-ready (with LiveKit participant verification), voice-session control listener, ai-stopped, call
completion/release, handoff-failed path, durable call events, current-assignment recovery endpoint.
**Out:** the receptionist call UI (F12).

## Specification
- Redis keys: `call:{id}` hash (`state`, `room_name`, `business_id`, `voice_session_id`, `receptionist_id`,
  `handoff_id`, `preferred_language`, `offer_deadline`), `busy:{receptionist_id}` = handoff_id, `presence:{rid}` (F07),
  sorted set `handoff:deadlines` (member call_id:handoff_id, score deadline), set `handoff:tried:{call_id}`.
- States: `initiated → ai_active → offered → joining → human_connecting → human_active → ended`; `offered|joining →
  ai_active` on decline/timeout/failure.
- `POST /internal/calls/{id}/request-handoff {reason, preferred_language, customer_concern}`:
  persist reason/language/concern; candidates = receptionists assigned to the business whose languages include the
  preferred language (Postgres), excluding `handoff:tried`; for each, run **CLAIM** Lua (call.state == `ai_active` ∧
  presence exists ∧ busy absent → set busy=handoff_id, call.state=`offered`, receptionist_id, handoff_id,
  offer_deadline) and on success publish to `api:{presence.process_id}` `{connection_id, payload:{type:
  "handoff.offered", call_id, handoff_id, business_id, business_name, preferred_language, customer_concern,
  reason, offer_expires_at}}`, add to `handoff:deadlines`, record `call_events(handoff_offered)`, return
  `{status:"offered"}`. No candidate → `{status:"no_receptionist_available", reason:"none_online_for_language"|
  "no_language_match"}`.
- `POST /api/calls/{id}/accept {handoff_id}` (receptionist): Lua `offered→joining` iff receptionist_id/handoff_id match
  (else 409); returns `{roomName, serverUrl, participantToken (identity receptionist-{rid}, name full_name), context}`.
- `POST /api/calls/{id}/decline {handoff_id}`: Lua release (busy deleted iff value == handoff_id; call → ai_active iff
  handoff_id matches), add rid to `handoff:tried`, then re-run candidate selection; none left → handoff failed.
- Sweeper (each FastAPI process, every 1 s; safe due to Lua checks): expired offers in `offered` → same as decline with
  reason `timeout` + `handoff.cancelled` to the receptionist.
- Handoff failed → `call.state=ai_active`, publish `voice:{voice_session_id}` `{type:"handoff.failed", reason}`;
  the agent apologises and offers a callback booking.
- `POST /api/calls/{id}/receptionist-ready {handoff_id}`: verify via LiveKit `RoomService.list_participants` that
  identity `receptionist-{rid}` is in the room (else 409 "not yet connected"); Lua `joining→human_connecting`; publish
  `voice:{voice_session_id}` `{type:"receptionist.ready", call_id, handoff_id}`.
- Voice control listener (one per AgentSession): subscribe, register, loop `get_message(timeout=2)` + reconcile from
  `call:{id}`; on `human_connecting`: speak a one-sentence transfer line (bounded wait ≤ 4 s), disable audio in/out,
  `interrupt(force=True)`, `aclose()`, `POST /internal/calls/{id}/ai-stopped {voice_session_id, handoff_id}`. On
  `handoff.failed` → inject instructions to apologise and offer a callback.
- `POST /internal/calls/{id}/ai-stopped`: validate voice_session_id/handoff_id/state; Lua `human_connecting →
  human_active`; DB `human_connected_at`; publish `call.human_active` to the receptionist (via current presence/
  connection routing).
- `POST /api/calls/{id}/complete` (assigned receptionist) and customer hang-up/disconnect: `state=ended`, delete busy
  iff matches, DB ended, delete LiveKit room, publish `call.ended` to receptionist.
- `GET /api/receptionist/current-call` → the receptionist's active call (state offered/joining/human_*), so a reloaded
  browser recovers.
- Every transition is idempotent for retries with the same handoff_id and recorded in `call_events`.

## Test plan
- Unit/Redis: each Lua script (claim, accept, ready, ai-stopped, release) with matching and mismatching ids.
- API/integration with real Redis + Postgres, LiveKit `RoomService` faked: eligibility matrix (assignment × language ×
  presence × busy); two concurrent handoffs and one receptionist → one offered, other next/none; one call cannot be
  offered twice; decline → next candidate; timeout → next; exhaustion → `handoff.failed` published to the voice
  channel; ready without participant → 409; full happy path to `human_active`; completion releases busy.
- Multi-process integration: two uvicorn processes; receptionist WS on B; simulated voice session (Python client
  subscribing to its voice channel) calls request-handoff on A → offer on B → accept/ready on A → voice session gets
  `receptionist.ready` → ai-stopped → B's socket gets `call.human_active`.
- Reconcile test: drop the `receptionist.ready` publish (test hook) → voice session still stops within 3 s.

## Acceptance criteria
- AC-11.1 Only receptionists who are assigned to the call's business, speak the preferred language, have live presence
  and are not busy are offered the call.
- AC-11.2 Under concurrency a receptionist is never offered two calls and a call is never offered to two receptionists
  at once (Lua-atomic claim; verified by concurrent test).
- AC-11.3 The offer reaches the receptionist's socket even when the request is handled by a different FastAPI process.
- AC-11.4 Decline and offer timeout release the receptionist (only if the handoff id matches) and offer the call to
  the next eligible receptionist; when none remain the voice session receives `handoff.failed` and the call returns to
  `ai_active`.
- AC-11.5 `receptionist-ready` succeeds only when the receptionist participant is verified in the LiveKit room; the
  owning voice session (and only it) receives `receptionist.ready`.
- AC-11.6 The AI stops speaking and closes its session before the call becomes `human_active`; the receptionist
  receives `call.human_active` only after `ai-stopped` is acknowledged.
- AC-11.7 If the `receptionist.ready` pub/sub message is lost, the voice session still detects `human_connecting` via
  reconciliation and stops within 3 s.
- AC-11.8 Completing or hanging up ends the call in Redis and Postgres, releases the receptionist (who can be offered a
  new call), and deletes the LiveKit room.
- AC-11.9 Every state transition is recorded in `call_events`, and retried requests with the same handoff id are
  idempotent.
