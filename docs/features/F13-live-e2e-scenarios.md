# F13 — Live end-to-end scenario verification

## Goal
Prove the complete product works with the real paid services — LiveKit Cloud, Deepgram, `gpt-5-nano`, ElevenLabs,
S3, OpenAI embeddings — across the key multilingual scenarios, and record evidence.

## Scope
**In:** a scenario harness and run report. The caller side is either a **scripted caller** (Python LiveKit
participant that publishes TTS-generated utterances turn by turn, waiting for the agent to finish speaking) or a
Chromium page with a fake microphone WAV; the receptionist side is a real browser (Playwright). Fixes for any defects
found are part of this feature.
**Out:** load testing.

## Scenarios
| ID | Caller | Expected |
|---|---|---|
| S1 | English caller asks for the next available appointment and books it giving name/email | AI calls slot tools, books; booking `booked_by_type=ai` linked to the call appears for the owner and receptionists |
| S2 | German caller asks for a human | Language confirmed as German; offer goes only to an online German speaker (Anna or Lukas), never Ravi; accept → human_active |
| S3 | Hindi caller asks for a human | Offer goes to Ravi only |
| S4 | Spanish caller asks for a human while Sofia is unassigned | AI says nobody is available and offers a callback; after the admin assigns Sofia and she is online, a new Spanish call is offered to Sofia |
| S5 | Caller asks a question answered only in an uploaded document (e.g. emergency call-out fee) | AI calls the knowledge tool and states the fee from the document |
| S6 | Two eligible receptionists online, first declines | Second receives the offer and accepts |

## Acceptance criteria
- AC-13.1 S1–S6 each pass at least once with the real services; the run report records call ids, transcripts (excerpt),
  tool calls and the routed receptionist.
- AC-13.2 In S2/S3/S4 no receptionist who lacks the preferred language receives an offer (verified from `call_events`).
- AC-13.3 Agent replies are in the caller's language in S2, S3 and S4 (transcript check).
- AC-13.4 Median time from end of caller utterance to the first agent audio is measured and reported (informational;
  target < 3 s).
- AC-13.5 The full default test suite (unit, API, integration, e2e with mocks) is green after any fixes made here.
- AC-13.6 Total paid-API cost of the verification run is estimated in the report.
