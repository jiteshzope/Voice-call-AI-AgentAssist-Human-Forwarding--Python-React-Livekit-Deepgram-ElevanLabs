# F08 — Hybrid RAG retrieval & knowledge search

## Goal
Answer caller questions from the business's own documents using hybrid retrieval (semantic + keyword with rank fusion
and optional reranking), exposed to the receptionist search bar, the business owner and the voice agent through one
service.

## Scope
**In:** retrieval service, LLM provider abstraction (openai/mock) for rerank and grounded answers, search endpoints
(receptionist, owner, internal), receptionist search UI, retrieval quality tests.
**Out:** voice agent wiring (F10 consumes the internal endpoint).

## Specification
- `app/rag/retrieval.py: search(business_id, query, top_k=5, rerank=bool, answer=bool)`:
  1. Only chunks whose `document_version_id` is the document's `active_version_id`, whose version is `ready`, whose
     `business_id` matches, and whose `embedding_model` equals the configured model.
  2. Semantic: embed query → `ORDER BY embedding <=> :q LIMIT 20`.
  3. Keyword: `websearch_to_tsquery('simple', :q)` against `tsv`, `ts_rank_cd` → top 20.
  4. Reciprocal Rank Fusion: `score = Σ 1/(60 + rank)`; dedupe by chunk id; keep top `max(top_k*2, 10)`.
  5. Optional rerank (`RAG_RERANK=true`): LLM scores candidates 0–10 for relevance (one JSON call); mock reranker uses
     token overlap. Fallback to fused order on any LLM error.
  6. Return `[{chunk_id, document_id, filename, heading, page, content, score, sources:["vector","keyword"]}]`.
  7. Optional answer: LLM answers **only** from the returned passages with `[n]` citations, replying "I could not
     find this in the business documents." when unsupported; mock returns an extractive answer from the top passage.
- LLM provider interface `complete_json(system, user, schema)` / `complete_text(...)`: `openai` (`gpt-5-nano`,
  `reasoning_effort=minimal`) and `mock`.
- Endpoints: `POST /api/receptionist/businesses/{id}/knowledge/search {query, answer?:bool}` (assigned only),
  `POST /api/business/knowledge/search` (own business), `POST /internal/businesses/{id}/knowledge/search`
  (internal token). Query 2–500 chars (422 otherwise).
- UI: search bar on the receptionist business workspace; shows the answer (when requested) and passage cards with
  filename, section, page and highlighted query terms; empty state "No matching information found".

## Test plan
- Unit: RRF math, dedupe, reranker fallback, mock answer/citation format.
- Integration: fixture corpus of 3 documents (services & prices, opening hours/emergency policy, warranty FAQ) for
  Müller plus a different-business document containing the same keywords: 10 labelled questions (EN + DE) must
  return the expected chunk in top 3 using mock embeddings; other-business chunks never returned; non-active versions
  never returned; keyword-only query (exact product code) found via FTS.
- Live (marker `live`): same labelled set with real embeddings — top-3 hit rate ≥ 90 %; one real grounded answer
  contains a citation.
- E2E: Anna searches "emergency call-out fee" and sees the passage from the uploaded doc.

## Acceptance criteria
- AC-08.1 Retrieval returns only chunks from the requesting business's active, ready versions with the configured
  embedding model.
- AC-08.2 Fused results combine vector and keyword candidates; each result lists which retrievers found it; an exact
  code/term present only lexically is still retrieved.
- AC-08.3 On the labelled set, the expected chunk is in the top 3 for ≥ 9/10 questions (mock embeddings) and ≥ 9/10
  with real embeddings (live run).
- AC-08.4 With answer=true, the answer cites passages as `[n]`; for an unanswerable question the fixed "could not find"
  response is returned.
- AC-08.5 Unassigned receptionists get 403; the internal endpoint rejects requests without the internal token (401).
- AC-08.6 Playwright: receptionist search bar shows the relevant passage for an uploaded document.
