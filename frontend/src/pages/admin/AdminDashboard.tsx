import { useCallback, useEffect, useState, type FormEvent } from "react";
import { LanguageBadges, LanguageChips } from "../../components/LanguageChips";
import { RoleShell } from "../../components/RoleShell";
import { ApiError, apiFetch } from "../../lib/api";
import { matchingLanguages } from "../../lib/languages";

interface BusinessRef {
  id: string;
  name: string;
}

export interface Receptionist {
  id: string;
  email: string;
  full_name: string;
  languages: string[];
  is_active: boolean;
  assigned_businesses: BusinessRef[];
}

export interface AdminBusiness {
  id: string;
  name: string;
  customer_languages: string[];
  phone_numbers: { id: string; e164: string; label: string }[];
  receptionists: { id: string; full_name: string; languages: string[] }[];
}

type Tab = "receptionists" | "businesses";

export function AdminDashboard() {
  const [tab, setTab] = useState<Tab>("receptionists");
  const [receptionists, setReceptionists] = useState<Receptionist[]>([]);
  const [businesses, setBusinesses] = useState<AdminBusiness[]>([]);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const [r, b] = await Promise.all([
        apiFetch<Receptionist[]>("/api/admin/receptionists"),
        apiFetch<AdminBusiness[]>("/api/admin/businesses"),
      ]);
      setReceptionists(r);
      setBusinesses(b);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load data");
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  return (
    <RoleShell>
      <h1 className="text-2xl font-semibold">Admin dashboard</h1>
      <p className="mt-1 text-sm text-slate-500">
        Create receptionist accounts and assign them to businesses whose customers speak their languages.
      </p>

      <div role="tablist" aria-label="Admin sections" className="mt-6 flex gap-2">
        {(["receptionists", "businesses"] as Tab[]).map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={tab === t}
            onClick={() => setTab(t)}
            className={`rounded-lg px-4 py-2 text-sm font-medium capitalize ${
              tab === t ? "bg-indigo-600 text-white" : "bg-white text-slate-700 ring-1 ring-slate-200 hover:bg-slate-50"
            }`}
          >
            {t}
          </button>
        ))}
      </div>

      {error && (
        <p role="alert" className="mt-4 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">
          {error}
        </p>
      )}

      <div className="mt-6">
        {tab === "receptionists" ? (
          <ReceptionistsTab receptionists={receptionists} onChanged={reload} />
        ) : (
          <BusinessesTab businesses={businesses} receptionists={receptionists} onChanged={reload} />
        )}
      </div>
    </RoleShell>
  );
}

function ReceptionistsTab({ receptionists, onChanged }: { receptionists: Receptionist[]; onChanged: () => Promise<void> }) {
  return (
    <div className="grid gap-6 lg:grid-cols-[2fr_1fr]">
      <div className="card overflow-hidden">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-4 py-3">Name</th>
              <th className="px-4 py-3">Languages</th>
              <th className="px-4 py-3">Assigned businesses</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {receptionists.map((r) => (
              <tr key={r.id} data-testid={`receptionist-row-${r.email}`}>
                <td className="px-4 py-3">
                  <div className="font-medium">{r.full_name}</div>
                  <div className="text-xs text-slate-500">{r.email}</div>
                </td>
                <td className="px-4 py-3">
                  <LanguageBadges codes={r.languages} />
                </td>
                <td className="px-4 py-3">
                  {r.assigned_businesses.length === 0 ? (
                    <span className="rounded-full bg-amber-50 px-2 py-0.5 text-xs text-amber-700">Unassigned</span>
                  ) : (
                    r.assigned_businesses.map((b) => b.name).join(", ")
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <NewReceptionistForm onCreated={onChanged} />
    </div>
  );
}

function NewReceptionistForm({ onCreated }: { onCreated: () => Promise<void> }) {
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [languages, setLanguages] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSuccess(null);
    if (languages.length === 0) {
      setError("Select at least one language");
      return;
    }
    setBusy(true);
    try {
      await apiFetch("/api/admin/receptionists", { body: { full_name: fullName, email, password, languages } });
      setSuccess(`Created ${fullName}`);
      setFullName("");
      setEmail("");
      setPassword("");
      setLanguages([]);
      await onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create receptionist");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card space-y-4 p-5" onSubmit={submit} aria-label="New receptionist">
      <h2 className="font-semibold">New receptionist</h2>
      <div>
        <label className="label" htmlFor="r-name">
          Full name
        </label>
        <input id="r-name" className="input" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
      </div>
      <div>
        <label className="label" htmlFor="r-email">
          Email
        </label>
        <input id="r-email" type="email" className="input" value={email} onChange={(e) => setEmail(e.target.value)} required />
      </div>
      <div>
        <label className="label" htmlFor="r-password">
          Initial password
        </label>
        <input
          id="r-password"
          type="password"
          className="input"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="new-password"
          required
        />
        <p className="mt-1 text-xs text-slate-500">At least 8 characters with a letter and a digit.</p>
      </div>
      <LanguageChips value={languages} onChange={setLanguages} label="Spoken languages" />
      {error && (
        <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">
          {error}
        </p>
      )}
      {success && <p className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-700">{success}</p>}
      <button type="submit" className="btn-primary w-full" disabled={busy}>
        Create receptionist
      </button>
    </form>
  );
}

function BusinessesTab({
  businesses,
  receptionists,
  onChanged,
}: {
  businesses: AdminBusiness[];
  receptionists: Receptionist[];
  onChanged: () => Promise<void>;
}) {
  return (
    <div className="space-y-6">
      {businesses.map((b) => (
        <BusinessCard key={b.id} business={b} receptionists={receptionists} onChanged={onChanged} />
      ))}
    </div>
  );
}

function BusinessCard({
  business,
  receptionists,
  onChanged,
}: {
  business: AdminBusiness;
  receptionists: Receptionist[];
  onChanged: () => Promise<void>;
}) {
  const [candidate, setCandidate] = useState("");
  const [error, setError] = useState<string | null>(null);
  const assignedIds = new Set(business.receptionists.map((r) => r.id));
  const candidates = receptionists.filter((r) => !assignedIds.has(r.id));

  async function assign() {
    if (!candidate) return;
    setError(null);
    try {
      await apiFetch(`/api/admin/businesses/${business.id}/receptionists/${candidate}`, { method: "PUT" });
      setCandidate("");
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Assignment failed");
    }
  }

  async function unassign(receptionistId: string) {
    setError(null);
    try {
      await apiFetch(`/api/admin/businesses/${business.id}/receptionists/${receptionistId}`, { method: "DELETE" });
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unassignment failed");
    }
  }

  return (
    <section className="card p-5" aria-label={business.name} data-testid={`business-card-${business.id}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">{business.name}</h2>
          <p className="text-xs text-slate-500">{business.phone_numbers.map((p) => p.e164).join(" · ")}</p>
        </div>
        <div className="text-right text-sm">
          <div className="mb-1 text-xs uppercase tracking-wide text-slate-500">Customer languages</div>
          <LanguageBadges codes={business.customer_languages} />
        </div>
      </div>

      <h3 className="mt-5 text-sm font-medium text-slate-700">Assigned receptionists</h3>
      {business.receptionists.length === 0 ? (
        <p className="mt-2 text-sm text-slate-500">No receptionists assigned.</p>
      ) : (
        <ul className="mt-2 divide-y divide-slate-100 rounded-lg border border-slate-100">
          {business.receptionists.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-3 px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{r.full_name}</span>
                <LanguageBadges codes={r.languages} highlight={matchingLanguages(r.languages, business.customer_languages)} />
              </div>
              <button
                type="button"
                className="btn-secondary px-3 py-1 text-xs"
                onClick={() => void unassign(r.id)}
                aria-label={`Remove ${r.full_name}`}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="mt-4 flex flex-wrap items-end gap-2">
        <div className="min-w-64 flex-1">
          <label className="label" htmlFor={`assign-${business.id}`}>
            Assign receptionist
          </label>
          <select
            id={`assign-${business.id}`}
            className="input"
            value={candidate}
            onChange={(e) => setCandidate(e.target.value)}
          >
            <option value="">Select a receptionist…</option>
            {candidates.map((r) => {
              const matches = matchingLanguages(r.languages, business.customer_languages);
              return (
                <option key={r.id} value={r.id}>
                  {r.full_name} — {r.languages.join(", ")}
                  {matches.length ? ` ✓ speaks ${matches.join(", ")}` : " (no matching language)"}
                </option>
              );
            })}
          </select>
        </div>
        <button type="button" className="btn-primary" disabled={!candidate} onClick={() => void assign()}>
          Assign
        </button>
      </div>
      {candidate && (
        <div className="mt-2 text-sm">
          <LanguageBadges
            codes={receptionists.find((r) => r.id === candidate)?.languages ?? []}
            highlight={matchingLanguages(
              receptionists.find((r) => r.id === candidate)?.languages ?? [],
              business.customer_languages,
            )}
          />
        </div>
      )}
      {error && (
        <p role="alert" className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">
          {error}
        </p>
      )}
    </section>
  );
}
