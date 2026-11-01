import { useState, type FormEvent, type ReactNode } from "react";
import { ApiError, apiFetch } from "../lib/api";

export interface Passage {
  chunk_id: string;
  document_id: string;
  filename: string;
  heading: string | null;
  page: number | null;
  content: string;
  score: number;
  sources: string[];
}

interface SearchResult {
  query: string;
  passages: Passage[];
  answer: string | null;
}

/** Wrap query terms (≥3 chars) in <mark> for quick scanning. */
export function highlight(text: string, query: string): ReactNode[] {
  const terms = [...new Set(query.toLowerCase().match(/[\p{L}\p{N}-]{3,}/gu) ?? [])];
  if (terms.length === 0) return [text];
  const escaped = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const pattern = new RegExp(`(${escaped.join("|")})`, "giu");
  return text.split(pattern).map((part, i) =>
    terms.includes(part.toLowerCase()) ? (
      <mark key={i} className="rounded bg-amber-100 px-0.5">
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

/** Body of a chunk without its "Document: … | Section: …" contextual header line. */
function body(content: string): string {
  return content.startsWith("Document:") ? content.split("\n").slice(1).join("\n") : content;
}

export function KnowledgeSearch({ businessId, initialQuery = "" }: { businessId: string; initialQuery?: string }) {
  const [query, setQuery] = useState(initialQuery);
  const [result, setResult] = useState<SearchResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function search(event: FormEvent) {
    event.preventDefault();
    if (query.trim().length < 2) return;
    setBusy(true);
    setError(null);
    try {
      setResult(
        await apiFetch<SearchResult>(`/api/receptionist/businesses/${businessId}/knowledge/search`, {
          body: { query, answer: true },
        }),
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Search failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card p-5" aria-label="Knowledge search">
      <h2 className="text-base font-semibold">Knowledge base</h2>
      <form onSubmit={search} className="mt-3 flex gap-2" role="search">
        <label htmlFor="kb-query" className="sr-only">
          Search the business documents
        </label>
        <input
          id="kb-query"
          className="input"
          placeholder="e.g. emergency call-out fee"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button type="submit" className="btn-primary" disabled={busy || query.trim().length < 2}>
          {busy ? "Searching…" : "Search"}
        </button>
      </form>
      {error && (
        <p role="alert" className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">
          {error}
        </p>
      )}
      {result && (
        <div className="mt-4 space-y-3" data-testid="kb-results">
          {result.answer && (
            <div className="rounded-lg border border-indigo-100 bg-indigo-50 p-3 text-sm text-indigo-900" data-testid="kb-answer">
              <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-indigo-500">Suggested answer</div>
              {result.answer}
            </div>
          )}
          {result.passages.length === 0 ? (
            <p className="text-sm text-slate-500">No matching information found.</p>
          ) : (
            <ol className="space-y-2">
              {result.passages.map((p, i) => (
                <li key={p.chunk_id} className="rounded-lg border border-slate-200 p-3 text-sm" data-testid="kb-passage">
                  <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                    <span className="font-semibold text-slate-700">[{i + 1}]</span>
                    <span>{p.filename}</span>
                    {p.heading && <span>· {p.heading}</span>}
                    {p.page && <span>· page {p.page}</span>}
                  </div>
                  <p className="whitespace-pre-line text-slate-800">{highlight(body(p.content), result.query)}</p>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </section>
  );
}
