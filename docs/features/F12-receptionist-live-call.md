# F12 — Receptionist live-call UI

## Goal
The receptionist is rung with a clear incoming-call notification, accepts or declines with green/red phone buttons,
and on accepting lands in the caller's business workspace with the AI conversation so far, the AI's understanding of
the concern, the collected customer details, appointment slots and knowledge search — then talks to the caller live.

## Scope
**In:** incoming-call overlay (global on receptionist pages), ring sound + countdown, accept/decline wiring, live call
panel (LiveKit join muted → unmute on `call.human_active`, mute toggle, end call), call context panel (transcript,
concern, details, preferred language), booking form prefilled from collected details and linked to the call,
customer-side status updates, current-call recovery after reload.
**Out:** new backend orchestration (F11 provides it).

## Specification
- `GET /api/calls/{id}/context` (assigned/offered receptionist only) → call details, AI concern summary, handoff
  reason, preferred language, collected customer name/email/phone (caller number as fallback phone), transcript
  entries.
- Overlay on `handoff.offered`: business name, preferred language (flag + name), concern summary, waiting time,
  countdown to `offer_expires_at`; buttons: green phone (**Accept**) and red phone (**Decline**) with accessible labels;
  ring tone loops until action/expiry (respecting browser autoplay rules: muted fallback with visual pulse).
  `handoff.cancelled` closes it with a toast "Call was taken or expired".
- Accept → `POST /accept` → navigate to `/receptionist/businesses/{business_id}?call={call_id}` → join LiveKit with
  mic **muted** → `POST /receptionist-ready` (retry up to 5× with 500 ms backoff while the server reports "not yet
  connected") → status "Connecting…" → on `call.human_active` unmute → status "Live with caller" + timer.
- Call panel: mute/unmute, **End call** (confirm) → `POST /complete` → leaves room, panel shows summary.
  `call.ended` (customer hung up) → banner "Caller hung up".
- Booking in call mode: the book modal is prefilled (name, email, phone, preferred language) and sends `call_id`.
- Customer view: when the receptionist participant joins and the agent leaves, status changes to
  "Speaking with <receptionist name>"; customer hears the receptionist's audio.
- Reload during a call → `GET /api/receptionist/current-call` restores the call panel.

## Test plan
- Vitest: overlay renders details and countdown; buttons call handlers; booking modal prefill.
- E2E (Playwright, real LiveKit, voice worker with scripted mock LLM, Chromium fake audio): customer context starts a
  call whose audio says "I want to talk to a human" (English) → Anna's context (logged in, assigned, speaks English)
  sees the overlay with the concern → accepts → workspace shows transcript & concern → status Live → customer view
  shows "Speaking with Anna Schmidt" → Anna books a slot with prefilled details → booking linked to call → Anna ends
  call → customer view shows call ended.
- E2E decline path: two eligible receptionists online; the first declines → the second receives the offer.

## Acceptance criteria
- AC-12.1 An offered receptionist sees the incoming-call overlay with business, preferred language, concern summary,
  countdown, a green Accept and a red Decline phone button.
- AC-12.2 Accepting navigates to the caller's business workspace showing the AI transcript so far, the AI concern
  summary, collected customer details, appointment slots and the knowledge search bar.
- AC-12.3 The receptionist's microphone stays muted until `call.human_active`, then the status shows "Live with
  caller"; the customer view shows "Speaking with <receptionist name>" and the AI agent has left the room.
- AC-12.4 The booking modal in call mode is prefilled with the collected details, and the created booking is linked to
  the call.
- AC-12.5 Declining closes the overlay and the next eligible receptionist is offered the call (Playwright with two
  receptionist contexts).
- AC-12.6 Ending the call (receptionist) or hanging up (customer) updates both UIs and releases the receptionist for
  new offers.
- AC-12.7 Reloading the receptionist page during a live call restores the call panel.
