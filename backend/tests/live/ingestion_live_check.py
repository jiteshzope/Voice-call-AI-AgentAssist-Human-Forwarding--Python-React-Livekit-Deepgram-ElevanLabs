"""Live end-to-end ingestion check against a running dev stack (FastAPI + dispatcher + Celery worker).

    uv run python -m tests.live.ingestion_live_check [--api http://127.0.0.1:8000]

Uploads a small FAQ as the seeded business owner, then polls until the version is ready, printing the dispatch
latency (uploaded → queued), total time, chunk count and the embedding model recorded in the database.
"""

from __future__ import annotations

import argparse
import sys
import time

import httpx
import sqlalchemy as sa

from app.config import get_settings

FAQ = """# Müller Haustechnik — live ingestion check

## Emergency service
Our emergency call-out fee is 89 EUR on weekdays and 129 EUR at night, on weekends and on public holidays.

## Warranty
All installations come with a 5-year warranty on labour (WartungsPlus plan, product code WP-2040).
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    with httpx.Client(base_url=args.api, timeout=30) as c:
        token = c.post(
            "/api/auth/login",
            json={"email": "owner@mueller-haustechnik.demo", "password": "Business@12345", "role": "business"},
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        t0 = time.time()
        r = c.post("/api/business/documents", files={"file": ("live-check-faq.md", FAQ.encode())}, headers=headers)
        r.raise_for_status()
        doc_id = r.json()["id"]
        print(f"uploaded {doc_id} in {time.time() - t0:.2f}s")
        t0 = time.time()  # measure dispatch latency from the moment the upload (S3 + DB commit) returned
        queued_at = None
        status = "uploaded"
        while time.time() - t0 < 180:
            docs = c.get("/api/business/documents", headers=headers).json()
            doc = next(d for d in docs if d["id"] == doc_id)
            if doc["status"] != status:
                status = doc["status"]
                print(f"  {time.time() - t0:6.2f}s  status={status}")
                if status in ("queued", "processing", "ready") and queued_at is None:
                    queued_at = time.time() - t0
            if status in ("ready", "failed"):
                break
            time.sleep(0.2)
    engine = sa.create_engine(get_settings().sync_database_url)
    with engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "select v.status, v.chunk_count, v.embedding_model, v.error, "
                "(select vector_dims(embedding) from document_chunks c where c.document_version_id = v.id limit 1) "
                "from document_versions v where v.document_id = :d"
            ),
            {"d": doc_id},
        ).one()
    engine.dispose()
    print(f"dispatch latency (upload returned -> queued): {queued_at:.2f}s" if queued_at else "never dispatched")
    print(f"final: status={row[0]} chunks={row[1]} model={row[2]} dims={row[4]} error={row[3]}")
    return 0 if row[0] == "ready" else 1


if __name__ == "__main__":
    sys.exit(main())
