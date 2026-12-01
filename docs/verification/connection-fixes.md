# Verification: lost connections (F6 and F7 of the telemetry audit)

Run on 2026-12-01. Every test below was run on the unfixed code first and failed there. Suite: **381 passed, 7 deselected**.

| Problem | Before | Fix | After |
|---|---|---|---|
| **F6** A failing embedding call left the parallel keyword query running on a session that was being closed | 20 of 20 searches failed with `IllegalStateChangeError`, which hid the real error; connections lost (pool of 15 per process) | `_retrieve_concurrently` waits for both retrievers, then raises the first error | 20 of 20 report `embedding service is down`; pool back to its start value; the next search works; also covered: keyword query fails, caller cancels |
| **F7a** Client and server both dropped idle connections after 5 s | a connection idle for 7 s is aborted by the server | uvicorn `--timeout-keep-alive 75` (Dockerfile, devstack, tests); the voice worker's 5 s is explicit and a test keeps them 30 s apart | idle 8 s and 40 s: same connection, 200 |
| **F7b** (found by drilling F7a) After every unhandled 500 the server closed the connection without announcing it, so the next, unrelated request failed with `ReadError`. Starlette re-raises after answering and uvicorn then closes. | second request on the connection fails; in the drill 4 of 60 searches and the first healthy request after them | `HandleUnhandledErrors` answers inside the application; a response already under way is still broken off | the next request works, three times in a row |

F7b is what could reach a caller: bookings and handoff requests are sent exactly once, so a failed knowledge search could make the
agent say that the booking system is not reachable.

Side effects, wanted: unexpected errors now answer `{"detail": "Something went wrong on our side. Please try again."}` and carry
CORS headers, so the browser shows a message instead of a network failure. Unchanged and asserted: one ERROR log line with
the traceback and trace id, the request span has status ERROR and the exception, `http.server.request.duration` counts
the 500 (the 5xx alert and panels read it), nothing of the exception text reaches the client.

Drill with the production image (`CMD` as deployed, two workers, OpenAI unreachable), before F7b / after:
- 60 concurrent searches: 56 × 500 and 4 × `ReadError` / **60 × 500**, each logged with its real cause
- next 20 database requests: first one `ReadError` / **20 × 200 in 0.2 s**, health ok, no connection stuck in a transaction
