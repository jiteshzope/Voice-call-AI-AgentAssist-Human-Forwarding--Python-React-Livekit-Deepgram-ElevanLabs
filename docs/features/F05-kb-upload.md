# F05 — Knowledge base: upload to S3, list, download

## Goal
The business owner uploads knowledge documents that FastAPI stores in S3, sees them listed with a processing status,
and downloads them by clicking. The upload atomically records an outbox event for ingestion (consumed in F06).

## Scope
**In:** `documents`, `document_versions`, `outbox` tables; S3 storage service; upload/list/download endpoints;
Knowledge base page.
**Out:** ingestion processing (F06), live status push (F07), deletion (explicitly excluded by the brief).

## Specification
- Allowed types: PDF, DOCX, TXT, Markdown; max `MAX_UPLOAD_MB` (default 10). Type is checked by extension **and**
  content sniffing (PDF `%PDF-` magic, DOCX zip with `word/document.xml`, text must decode as UTF-8). Rejected → 415;
  too large → 413 (streamed size check, never buffering more than the limit + 1 chunk).
- Filenames are sanitised for display; the S3 key never uses the raw filename:
  `businesses/{business_id}/documents/{document_id}/v{version}/{uuid}{ext}`.
- Upload sequence: validate → compute sha256 → `put_object` (ServerSideEncryption `AES256`, ContentType,
  metadata business/document ids) → single DB transaction inserting `documents` (current_version=1,
  active_version_id=null), `document_versions` (status `uploaded`, s3_key, size, sha256) and `outbox`
  (`event_type="document.ingest"`, payload `{document_id, version_id, version}`, status `pending`). If the DB transaction
  fails, the S3 object is deleted and 500 is returned.
- `GET /api/business/documents` → `[{id, filename, content_type, size_bytes, status, version, created_at,
  chunk_count, error}]` newest first.
- `GET /api/business/documents/{id}/download` → `{url, expires_in}`: presigned GET (300 s) with
  `ResponseContentDisposition=attachment; filename="<sanitised>"`. Other business's document → 404.
- Receptionists assigned to the business may list/download its documents via
  `/api/receptionist/businesses/{id}/documents[/{doc_id}/download]` (read-only).
- UI `/business/documents`: upload control (file picker + Upload button, progress/disabled state, error messages),
  table (name, size, uploaded, status badge), clicking a row/name downloads via the presigned URL.

## Test plan
- Unit: content sniffing for each type and spoofed extension; filename sanitisation; key format.
- API (moto S3): upload success creates S3 object with SSE + 3 DB rows in one transaction; 415/413 cases; DB failure
  path deletes the S3 object (inject failure); list ordering; presigned URL contains attachment disposition; tenant
  isolation; receptionist read access only when assigned.
- Integration (real S3 from secrets, opt-in marker `s3live`): upload → object exists → download URL fetch returns the
  same bytes → cleanup.
- E2E: owner uploads `sample-faq.md` → row appears with status → clicking downloads a file with the same name.

## Acceptance criteria
- AC-05.1 Uploading a valid PDF/DOCX/TXT/MD stores the object in S3 under the specified key pattern with SSE-S3, and
  creates `documents`, `document_versions(status=uploaded)` and one `outbox(status=pending, event_type=document.ingest)`
  row in the same transaction.
- AC-05.2 A file with a disallowed type or spoofed extension returns 415; a file over the limit returns 413; nothing
  is written to S3 or the DB in either case.
- AC-05.3 If the DB transaction fails after the S3 put, the S3 object is removed (verified with moto).
- AC-05.4 The document list shows the uploaded document with filename, size, status and date; clicking it downloads
  the original bytes via a presigned URL with `Content-Disposition: attachment`.
- AC-05.5 Another business cannot list or download the document (404); an assigned receptionist can, an unassigned one
  gets 403.
- AC-05.6 The real-S3 integration test passes against the bucket configured in `secrets.txt` and cleans up after itself.
- AC-05.7 Playwright covers upload → list → download.
