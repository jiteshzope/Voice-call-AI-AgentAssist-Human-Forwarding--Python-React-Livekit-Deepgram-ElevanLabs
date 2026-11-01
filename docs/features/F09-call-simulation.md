# F09 — Call simulator & call session start

## Goal
From the home page, pick a simulated line (dummy customer number + registered business number) and press
**"Talk to us on live call"** to join a real LiveKit audio room created for that call, with the voice agent dispatched
into it.

## Scope
**In:** `calls`, `call_events`, `call_transcript_entries` tables; simulation lines endpoint; call start/hang-up
endpoints; LiveKit token + explicit agent dispatch; Redis call hash; home page tiles and in-call screen (status, timer,
mute, hang up, transcript panel, participant list).
**Out:** agent behaviour (F10), handoff (F11).

## Specification
- `GET /api/simulation/lines` (public) → registered business numbers paired round-robin with a static list of 4 dummy
  customer numbers (`+49 40 66969 101…104`, labelled with a language hint for testers: German, English, Hindi,
  Spanish) → `[{id, customerPhoneNumber, customerLabel, businessPhoneNumber, businessName, businessNumberLabel}]`.
- `POST /api/calls/start {customerPhoneNumber, businessPhoneNumber}` (public, rate limited 10/min/IP):
  normalise numbers; business number must be registered → else 404 "This number is not in service"; customer number
  must be E.164 → else 422. Creates `calls` (status `initiated`, room `call-{id}`), `call_events(started)`, Redis
  `call:{id}` hash (`state=initiated`, `room_name`, `business_id`, TTL 6 h), and returns
  `{callId, roomName, serverUrl, participantToken, customerAccessToken}`.
  - Customer token: identity `customer-{callId}`, name = customer number, grants room join/publish/subscribe for that
    room only, TTL 1 h, `RoomConfiguration(agents=[RoomAgentDispatch(agent_name=AGENT_NAME,
    metadata={"call_id": …})])`.
  - `customerAccessToken`: random 32-byte token, stored as sha256 hash on the call.
- `POST /api/calls/{id}/hangup` with header `X-Call-Token` → status `ended`, `ended_at`, `end_reason=customer_hangup`,
  Redis state `ended`, LiveKit room deleted (best effort), receptionist released (F11 hook). Wrong token → 403;
  idempotent.
- `calls` columns: id, business_id, business_phone_number, customer_phone_number, room_name, status, preferred_language,
  customer_name, customer_email, customer_phone, customer_concern, handoff_reason, assigned_receptionist_id, started_at,
  ai_connected_at, handoff_requested_at, human_connected_at, ended_at, end_reason, customer_token_hash.
- UI `/`: grid of tiles (customer number + label, arrow, business name + number); selecting highlights a tile; button
  **"Talk to us on live call"** (disabled until selection). In-call view: status line (Connecting… / Connected to AI
  assistant / Waiting for a receptionist / Speaking with <name>), call timer, mute toggle, red hang-up button,
  live transcript (LiveKit transcription streams), participants list. Microphone permission errors are shown clearly.

## Test plan
- Unit: line pairing, number normalisation.
- API: lines list only registered numbers; start with unregistered number 404; start success returns a decodable
  LiveKit JWT with the room grant, identity and agent dispatch metadata; Redis hash created; hang-up auth and
  idempotency; rate limit.
- Integration (real LiveKit, marker `livekit`): after start, a Python test participant joins with the returned token
  and `RoomService.list_participants` shows it; hang-up deletes the room.
- E2E (Chromium fake mic): select a tile → press the button → status reaches "Connected"/participant shown → hang up
  returns to the tiles.

## Acceptance criteria
- AC-09.1 The home page lists simulated lines only for business numbers registered in the database (adding a number in
  Settings adds lines; removing removes them).
- AC-09.2 Starting a call with an unregistered business number returns 404 and the UI shows "This number is not in
  service".
- AC-09.3 Starting a valid call returns a LiveKit token whose grant is limited to room `call-{id}` and whose room
  configuration dispatches agent `AGENT_NAME` with `call_id` metadata; the call row and Redis hash exist.
- AC-09.4 The browser joins the LiveKit room with microphone audio published (verified server-side via LiveKit API
  during the e2e run).
- AC-09.5 Hang-up requires the call token, ends the call (DB + Redis), deletes the room, and is idempotent.
- AC-09.6 Playwright: tile selection → "Talk to us on live call" → in-call view → hang up.
