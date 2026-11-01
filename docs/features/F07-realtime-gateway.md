# F07 — Realtime gateway: WebSockets, per-process registry, Redis routing & presence

## Goal
Browsers keep an authenticated WebSocket to whichever FastAPI process they hit; any process (or worker) can deliver an
event to any connected user via Redis, and receptionist presence is tracked with heartbeats — the foundation for live
document status now and handoff offers in F11.

## Scope
**In:** WS ticket endpoint, `/ws` endpoint, per-process in-memory registry, process channels, user connection routing,
receptionist presence with ownership-checked refresh/removal, `notify_user`/`notify_business_owner` helpers, business
event relay, frontend realtime client (reconnect + heartbeat), live document status on the KB page, nginx LB profile
for multi-process testing.
**Out:** handoff events (F11).

## Specification
- `POST /api/realtime/ticket` (any authenticated role) → `{ticket, expires_in:30}`; ticket stored in Redis
  `wsticket:{ticket}` → user id/role, single use (GETDEL), TTL 30 s.
- `GET /ws?ticket=…` (WebSocket): invalid/expired/reused ticket → close code 4401. On accept:
  - `connection_id = uuid4`; `app.state.connections[connection_id] = websocket` (process memory only).
  - Redis hash `wsconn:user:{user_id}` field `connection_id` → `process_id` (key TTL 60 s, refreshed on heartbeat).
  - Receptionists additionally: `presence:{receptionist_id}` = `{"process_id","connection_id","since"}` with TTL
    `PRESENCE_TTL_S` (45 s) and `SADD receptionists {id}`.
  - Server sends `{"type":"connection.ready","connection_id","process_id"}`.
- Client sends `{"type":"heartbeat"}` every 15 s → server refreshes TTLs **only if** the stored presence
  `connection_id` equals its own (Lua script), replies `{"type":"heartbeat.ack"}`.
- On disconnect: remove local registry entry, `HDEL wsconn:user`, delete presence only if it still belongs to this
  connection (Lua compare-and-delete). Never clears call assignments/busy flags.
- Each process's lifespan subscribes to `api:{process_id}` and pattern `events:business:*`. Messages on
  `api:{process_id}`: `{"connection_id", "payload"}` → send payload to that local socket. Messages on
  `events:business:{id}`: the process looks up the business owner user id (cached) and forwards to the owner's
  connections **that it owns locally** (so each event is delivered exactly once per socket).
- `notify_user(user_id, payload)`: read `wsconn:user:{user_id}`, publish to each owning `api:{process_id}`.
- Frontend `RealtimeProvider`: obtains ticket, connects, heartbeats, exponential-backoff reconnect (1 s → 30 s), exposes
  `subscribe(type, handler)` and connection status; used on business and receptionist pages. Receptionist header shows
  "Online" / "Offline" indicator.
- KB page subscribes to `document.status` and updates the row's badge without reload.
- `docker compose --profile lb up nginx` exposes 58080 → round-robin to 8000/8001 with WS upgrade headers.

## Test plan
- Unit: Lua scripts (refresh-if-owner, delete-if-owner) against real Redis.
- API: ticket required/expired/reused → 4401; connection.ready message; heartbeat ack; presence key set with TTL for
  receptionist, not for business; disconnect removes presence; stale connection cannot delete a newer presence.
- Integration (two real uvicorn processes): receptionist WS on process B; `notify_user` called via a test-only
  internal endpoint on process A → message received on B's socket; business owner WS on B receives a
  `document.status` published by a Celery-side publisher; each event delivered exactly once.
- E2E (through nginx LB): upload a document; the status badge changes to **Ready** without page reload.

## Acceptance criteria
- AC-07.1 WebSocket connections without a valid single-use ticket are closed with code 4401; a ticket cannot be reused.
- AC-07.2 A connected receptionist has `presence:{id}` in Redis containing this process's id and the connection id,
  with TTL ≤ 45 s that is refreshed by heartbeats; after disconnect the key is gone within 1 s.
- AC-07.3 A heartbeat or disconnect from an older connection never refreshes or deletes the presence of a newer
  connection for the same receptionist.
- AC-07.4 An event published from process A reaches a socket held by process B (two separate OS processes), exactly
  once.
- AC-07.5 Document status events from the ingestion worker reach the business owner's socket, and the KB page badge
  transitions to Ready without reload (Playwright via the nginx load balancer).
- AC-07.6 The frontend reconnects automatically after the backend process restarts and shows the online indicator
  again.
- AC-07.7 No WebSocket object or other process-local state is stored in Redis (only ids and routing data).
