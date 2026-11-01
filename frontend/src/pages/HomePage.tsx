import { useEffect, useMemo, useState } from "react";
import { PhoneIcon } from "../components/Layout";
import { ApiError, apiFetch } from "../lib/api";
import { formatPhone } from "../lib/types";
import { CallScreen, type StartedCall } from "./call/CallScreen";

export interface SimulatedLine {
  id: string;
  customerPhoneNumber: string;
  customerLabel: string;
  businessPhoneNumber: string;
  businessName: string;
  businessNumberLabel: string;
}

export function HomePage() {
  const [lines, setLines] = useState<SimulatedLine[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [call, setCall] = useState<StartedCall | null>(null);

  useEffect(() => {
    apiFetch<SimulatedLine[]>("/api/simulation/lines", { anonymous: true })
      .then(setLines)
      .catch(() => setError("Could not load the simulated phone lines. Is the backend running?"));
  }, []);

  const groups = useMemo(() => {
    const map = new Map<string, SimulatedLine[]>();
    for (const line of lines ?? []) {
      const list = map.get(line.businessPhoneNumber) ?? [];
      list.push(line);
      map.set(line.businessPhoneNumber, list);
    }
    return [...map.values()];
  }, [lines]);

  const line = lines?.find((l) => l.id === selected) ?? null;

  async function startCall() {
    if (!line) return;
    setError(null);
    setStarting(true);
    try {
      const started = await apiFetch<StartedCall>("/api/calls/start", {
        body: { customerPhoneNumber: line.customerPhoneNumber, businessPhoneNumber: line.businessPhoneNumber },
        anonymous: true,
      });
      setCall({ ...started, customerPhoneNumber: line.customerPhoneNumber, businessPhoneNumber: line.businessPhoneNumber });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not start the call");
    } finally {
      setStarting(false);
    }
  }

  if (call) {
    return <CallScreen call={call} onClose={() => setCall(null)} />;
  }

  return (
    <section>
      <h1 className="text-2xl font-semibold">Call simulator</h1>
      <p className="mt-1 max-w-2xl text-slate-600">
        Pretend to be a customer phoning a business. Pick a caller and business line, then start a live voice call with
        the AI receptionist from your browser. Your microphone is used as the phone.
      </p>

      {error && (
        <p role="alert" className="mt-4 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">
          {error}
        </p>
      )}

      {lines === null && !error && <p className="mt-6 text-slate-500">Loading lines…</p>}
      {lines?.length === 0 && (
        <p className="mt-6 rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
          No business phone numbers are registered yet.
        </p>
      )}

      <div className="mt-6 space-y-6" role="radiogroup" aria-label="Simulated phone lines">
        {groups.map((group) => (
          <div key={group[0].businessPhoneNumber}>
            <h2 className="mb-2 text-sm font-semibold text-slate-700">
              {group[0].businessName}{" "}
              <span className="font-normal text-slate-500">
                · {formatPhone(group[0].businessPhoneNumber)}
                {group[0].businessNumberLabel ? ` (${group[0].businessNumberLabel})` : ""}
              </span>
            </h2>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {group.map((l) => {
                const active = l.id === selected;
                return (
                  <button
                    key={l.id}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    data-testid={`line-${l.customerPhoneNumber}-${l.businessPhoneNumber}`}
                    onClick={() => setSelected(l.id)}
                    className={`card p-4 text-left transition ${
                      active ? "border-indigo-500 ring-2 ring-indigo-200" : "hover:border-indigo-300"
                    }`}
                  >
                    <div className="text-xs uppercase tracking-wide text-slate-500">Caller</div>
                    <div className="font-mono text-sm font-medium">{formatPhone(l.customerPhoneNumber)}</div>
                    <div className="text-xs text-slate-500">{l.customerLabel}</div>
                    <div className="my-2 text-slate-300" aria-hidden="true">
                      ↓
                    </div>
                    <div className="text-xs uppercase tracking-wide text-slate-500">Calls</div>
                    <div className="font-mono text-sm font-medium">{formatPhone(l.businessPhoneNumber)}</div>
                    <div className="text-xs text-slate-500">{l.businessName}</div>
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>

      {lines && lines.length > 0 && (
        <div className="sticky bottom-4 mt-8 flex justify-center">
          <button
            type="button"
            className="btn bg-emerald-600 px-6 py-3 text-base text-white shadow-lg hover:bg-emerald-700"
            disabled={!line || starting}
            onClick={() => void startCall()}
          >
            <PhoneIcon className="h-5 w-5" />
            {starting ? "Dialling…" : "Talk to us on live call"}
          </button>
        </div>
      )}
    </section>
  );
}
