# F04 — Receptionist workspace: assigned businesses & booking

## Goal
A receptionist sees only the businesses assigned to them, opens a business workspace, and books or unbooks appointment
slots for callers; the business owner sees those bookings.

## Scope
**In:** receptionist business list/detail APIs and UI, booking + unbooking via a shared booking service (reused later
by the AI agent), concurrency-safe single booking per slot, owner visibility.
**Out:** knowledge search (F08), live call panel (F12).

## Specification
- `bookings`: id, slot_id, business_id, customer_name, customer_email, customer_phone, notes, preferred_language,
  status (`booked|cancelled`), booked_by_type (`receptionist|ai`), booked_by_user_id (nullable), call_id (nullable),
  created_at, cancelled_at, cancelled_by_user_id. Partial unique index: one `booked` row per slot.
- `app/services/booking.py`: `list_slots(business_id, from_date)`, `book_slot(...)`, `cancel_booking(...)`,
  `next_available_date_slots(business_id)` — single implementation used by REST and (F10) internal agent endpoints.
- Booking locks the slot row (`SELECT … FOR UPDATE`) and relies on the partial unique index as the final guard:
  concurrent attempts → exactly one 201, the rest 409 "Slot already booked". Past slots → 409.
- Customer fields: name 2–100 chars, valid email, phone E.164-ish (`+` and 6–15 digits after normalising), notes ≤ 500.
- Endpoints (role `receptionist`, must be assigned to the business, else 403; unknown business 404):
  - `GET /api/receptionist/businesses` → assigned businesses `{id, name, customer_languages, phone_numbers}`.
  - `GET /api/receptionist/businesses/{id}` → profile (description, opening hours, services, address).
  - `GET /api/receptionist/businesses/{id}/slots?from=` → same shape as the owner's list.
  - `POST /api/receptionist/businesses/{id}/slots/{slot_id}/booking {customer_name, customer_email, customer_phone,
    notes?, preferred_language?, call_id?}` → 201 booking.
  - `DELETE /api/receptionist/businesses/{id}/slots/{slot_id}/booking` → 204 (marks cancelled).
- UI `/receptionist`: cards of assigned businesses (empty state "No businesses assigned yet"). `/receptionist/businesses/:id`:
  business info panel + slots by date; available slot → "Book" opens modal (name, email, phone, notes); booked slot →
  shows customer + "Unbook" with confirmation.

## Test plan
- Unit: customer field validation.
- API: list only assigned businesses; 403 for unassigned business; book success; double booking 409; concurrent
  booking race (10 parallel requests → 1 success); unbook → slot available again → re-bookable; booking appears in
  owner's slot list; past slot 409.
- E2E: Anna logs in → sees Müller → books a slot for "Max Mustermann" → slot shows Booked → business owner (second
  browser context) sees the booking in Appointments → Anna unbooks → owner sees Available.
- E2E: Sofia (unassigned) sees the empty state.

## Acceptance criteria
- AC-04.1 A receptionist lists exactly their assigned businesses; an unassigned receptionist sees the empty state.
- AC-04.2 Accessing an unassigned business's detail, slots or booking endpoints returns 403.
- AC-04.3 Booking an available future slot returns 201 and the slot shows as booked (with customer details) to the
  receptionist and to the business owner.
- AC-04.4 Of 10 concurrent booking requests for one slot, exactly one succeeds and nine return 409.
- AC-04.5 Unbooking returns 204; the slot becomes available and can be booked again; the cancelled booking remains in
  the database with status `cancelled`.
- AC-04.6 Invalid customer details return 422 with field errors shown in the modal.
- AC-04.7 Playwright covers the Anna → owner booking/unbooking round trip across two browser contexts.
