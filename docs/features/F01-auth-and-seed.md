# F01 — Auth, data model & seed accounts

## Goal
Users for the three roles can log in through their own login page; the core identity tables exist and are seeded with
the demo admin, business and four receptionists of mixed languages.

## Scope
**In:** tables `users`, `businesses`, `business_phone_numbers`, `receptionist_profiles` (languages),
`receptionist_assignments`; Argon2 hashing; JWT issuance/validation; `POST /api/auth/login`, `GET /api/auth/me`; role
dependencies; login rate limiting; idempotent seed script; frontend auth context, three login pages (prefill flag),
protected route wrapper, logout, empty role dashboards.
**Out:** admin/business/receptionist features (F02–F04).

## Specification
- `users`: id (uuid), email (unique, stored lower-case), password_hash, role (`admin|business|receptionist`), full_name,
  is_active, created_at, updated_at, password_changed_at.
- `businesses`: id, owner_user_id (unique FK), name, description, address, opening_hours, services, timezone
  (default `Europe/Berlin`), customer_languages (text[]).
- `business_phone_numbers`: id, business_id, e164 (unique), label.
- `receptionist_profiles`: user_id (PK/FK), languages (text[], ≥1). Supported language codes:
  `de, en, es, fr, it, hi, pt, nl, ru, ja` (Deepgram nova-3 multilingual set).
- `receptionist_assignments`: (receptionist_id, business_id) PK, assigned_at, assigned_by.
- `POST /api/auth/login {email, password, role}` → `200 {access_token, token_type:"bearer", user:{id,email,role,full_name}}`.
  Wrong password, unknown email, inactive user, or role mismatch → `401 {"detail":"Invalid credentials"}` (same
  message for all, no user enumeration).
- 5 failed attempts per (email, client IP) within 5 minutes → `429` until the window passes.
- JWT: HS256, `sub`, `role`, `exp` (`ACCESS_TOKEN_TTL_MIN`, default 480), `iat`. Invalid/expired → 401.
  Tokens issued before `password_changed_at` are rejected.
- `GET /api/auth/me` → current user (+ `business_id` for business users, `languages` for receptionists).
- Seed: as listed in the overview §5; running it twice creates no duplicates and resets nothing the user changed
  except it guarantees the seed accounts exist.
- Frontend: `AuthProvider` keeps token in `sessionStorage`; login pages per role; on success navigate to
  `/admin`, `/business`, `/receptionist`; protected routes redirect unauthenticated users to the role's login page and
  users of another role to their own dashboard; "Log out" clears the session.
- `VITE_DEMO_PREFILL=true` pre-fills each login page with that role's seed credentials.

## Test plan
- Unit: password hash/verify, JWT encode/decode/expiry, token-before-password-change rejection.
- API: login success per role; wrong password; role mismatch; inactive user; rate limit 429; `/me` with/without token;
  expired token; seed idempotency (run twice → counts unchanged).
- Vitest: login form submits and shows error message on 401.
- E2E: each role logs in using prefilled credentials and lands on its dashboard; protected route redirect; logout.

## Acceptance criteria
- AC-01.1 Alembic migration creates the five tables with the stated constraints (unique email, unique e164, unique
  business owner, composite PK on assignments).
- AC-01.2 The seed creates exactly: 1 admin, 1 business user + business "Müller Haustechnik GmbH" with 2 phone numbers,
  4 receptionists with languages Anna[de,en], Ravi[en,hi], Lukas[de], Sofia[es,en,it]; Anna, Ravi, Lukas assigned to the
  business, Sofia unassigned. Running the seed a second time leaves all row counts unchanged.
- AC-01.3 Passwords are stored as Argon2 hashes (never plaintext).
- AC-01.4 Each seed account can log in via `POST /api/auth/login` with its role; using the wrong role, wrong password
  or unknown email returns the identical 401 body.
- AC-01.5 The 6th failed login for the same email+IP within 5 minutes returns 429.
- AC-01.6 `GET /api/auth/me` returns the user for a valid token and 401 for missing, malformed or expired tokens.
- AC-01.7 Playwright: admin, business and receptionist each log in with the prefilled fields (no typing) and see their
  dashboard heading; visiting `/admin` while logged out redirects to `/admin/login`; logging out returns to the login
  page and the dashboard is no longer reachable.
- AC-01.8 With `VITE_DEMO_PREFILL=false` the login fields are empty.
