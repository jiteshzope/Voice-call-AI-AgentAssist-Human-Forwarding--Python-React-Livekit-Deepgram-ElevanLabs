# F03 — Business dashboard: profile, phone numbers & appointment slots

## Goal
The business owner registers the phone numbers callers dial, maintains the profile the AI uses, and manages appointment
slots grouped by date with safe deletion.

## Scope
**In:** business profile view/edit, phone-number registration/removal, appointment slot create/list/delete, booked-slot
display (occupied + customer details); business dashboard shell with navigation (Appointments, Knowledge base,
Settings).
**Out:** bookings creation (F04), documents (F05).

## Specification
- All `/api/business/*` endpoints require role `business` and operate on the caller's own business only.
- `GET/PUT /api/business/profile` — name, description, address, opening_hours, services, customer_languages (supported
  codes), timezone (read-only).
- `GET /api/business/phone-numbers`, `POST {e164, label}` (201; must match `^\+49\d{6,13}$` after stripping spaces;
  globally unique → 409), `DELETE /{id}` (204). A business keeps at least one number (deleting the last → 409).
- `appointment_slots`: id, business_id, start_at, end_at (timestamptz), created_at. Postgres exclusion constraint
  prevents overlapping slots per business (`btree_gist`).
- `POST /api/business/slots {date:"YYYY-MM-DD", start_time:"HH:MM", end_time:"HH:MM"}` interpreted in the business
  timezone. Rules: end > start (422), duration 5–480 min (422), start in the future (422), no overlap with an existing
  slot (409 with message).
- `GET /api/business/slots?from=YYYY-MM-DD` (default today) → slots ordered by start, each with
  `{id, date, start_time, end_time, status:"available"|"booked", booking:{customer_name, customer_email,
  customer_phone, booked_by, created_at}|null}`.
- `DELETE /api/business/slots/{id}` → 204; booked slot → 409 "Unbook the appointment first"; other business's slot → 404.
- UI `/business` (Appointments): form (date picker, start, end, "Add slot"), list sectioned by date headings, each row
  shows time range + status badge (Available / Booked by <name>), "×" button → confirmation dialog "Delete this slot?"
  with **Yes** / **No**. Section **Upcoming appointments** lists booked slots with customer details.
- UI `/business/settings`: profile form + phone numbers list (add/remove).

## Test plan
- Unit: local date/time → UTC conversion across DST change (Europe/Berlin), E.164 normalisation.
- API: CRUD happy paths; validation (end ≤ start, past, overlap 409, adjacency allowed); isolation (business can't
  delete another business's slot); booked-slot deletion 409; phone number uniqueness and last-number rule.
- Vitest: slots grouped by date component.
- E2E: create two slots on one date and one on another → grouped under two date headings → delete one with **No**
  (still present) then **Yes** (removed); register a new phone number in Settings.

## Acceptance criteria
- AC-03.1 Creating a slot with date/start/end stores it in the business timezone and it is listed under its date
  heading in chronological order.
- AC-03.2 Overlapping slots are rejected with 409; touching slots (10:00–10:30 and 10:30–11:00) are both accepted;
  end ≤ start or past start → 422.
- AC-03.3 Clicking × opens a confirmation dialog; **No** keeps the slot, **Yes** deletes it (Playwright).
- AC-03.4 Deleting a booked slot returns 409 and the UI shows the message; booked slots display as occupied with the
  customer's name, email and phone.
- AC-03.5 The owner can add a German E.164 number (spaces allowed in input), duplicates return 409, invalid formats 422,
  and the last remaining number cannot be deleted.
- AC-03.6 A business user cannot read or modify another business's slots, numbers or profile (tested with a second
  business created in the test).
- AC-03.7 Profile edits persist and are returned by `GET /api/business/profile`.
