# F02 — Admin dashboard & receptionist password change

## Goal
The eGroup admin creates receptionist accounts with the languages they speak and explicitly assigns them to
businesses, using language information to pick suitable people. Receptionists can change only their password.

## Scope
**In:** admin APIs and UI for listing/creating receptionists, listing businesses, assigning/unassigning; language-match
indicator; receptionist change-password API and page.
**Out:** editing receptionist email/name/languages, deleting accounts, admin password reset (not requested).

## Specification
- All `/api/admin/*` endpoints require role `admin` (others → 403, anonymous → 401).
- `GET /api/admin/receptionists` → `[{id, email, full_name, languages, is_active, assigned_businesses:[{id,name}]}]`.
- `POST /api/admin/receptionists {email, full_name, password, languages[]}` → 201. Validation: valid email, unique
  (409 on duplicate), password ≥ 8 chars with at least one letter and one digit, languages non-empty subset of the
  supported codes (422 otherwise). New receptionists have **no assignments**.
- `GET /api/admin/businesses` → `[{id, name, customer_languages, phone_numbers, receptionists:[{id, full_name, languages}]}]`.
- `PUT /api/admin/businesses/{business_id}/receptionists/{receptionist_id}` → assign (idempotent, 200).
  `DELETE …` → unassign (idempotent, 204). Unknown ids → 404; assigning a non-receptionist user → 404.
- `POST /api/me/password {current_password, new_password}` (receptionist only): wrong current → 400; weak new → 422;
  success → 204 and `password_changed_at` updated so previously issued tokens stop working.
- UI `/admin`: tabs **Receptionists** (table + "New receptionist" form with multi-select language chips) and
  **Businesses** (card per business with its customer languages, assigned receptionists with remove buttons, and an
  "Assign receptionist" picker that lists unassigned receptionists and marks each with ✓ for languages that match the
  business's customer languages).
- UI `/receptionist/password`: current/new/confirm fields; success message; mismatch confirm shows inline error.

## Test plan
- API: authZ matrix (admin/business/receptionist/anonymous) on every admin route; create validation cases; duplicate
  email 409; assignment idempotency; unassign; change-password success/failure; old token rejected after change.
- Vitest: language chip multi-select; match indicator logic.
- E2E: admin creates receptionist "Test Person" [fr, en] → appears unassigned → assigns to Müller → card shows them →
  unassigns. Receptionist changes password, logs out, logs in with new password, old password fails.

## Acceptance criteria
- AC-02.1 Non-admin roles receive 403 and anonymous requests 401 on every `/api/admin/*` route.
- AC-02.2 Creating a receptionist with valid data returns 201; the account has the selected languages, can log in as a
  receptionist, and has zero assigned businesses.
- AC-02.3 Duplicate email → 409; empty or unsupported language → 422; weak password → 422.
- AC-02.4 Assign and unassign are idempotent; after assignment the receptionist's `/api/receptionist/businesses`
  (F04) or admin listing shows the business; after unassignment it does not.
- AC-02.5 The Businesses tab shows each business's customer languages and marks matching languages for candidate
  receptionists (e.g. Lukas[de] shows a ✓ for German on Müller).
- AC-02.6 A receptionist can change their password with the correct current password; the old password and old token
  stop working; a wrong current password returns 400. No endpoint lets a receptionist change email, name or languages.
- AC-02.7 Playwright covers: create receptionist → assign → verify → unassign; and the password change round-trip.
