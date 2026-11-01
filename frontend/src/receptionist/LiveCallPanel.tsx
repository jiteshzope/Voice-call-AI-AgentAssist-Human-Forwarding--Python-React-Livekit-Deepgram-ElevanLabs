import { useEffect, useState } from "react";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { languageName } from "../lib/languages";
import { useReceptionistCall, type ActiveCall } from "./ReceptionistCallContext";

const STATUS_TEXT: Record<ActiveCall["status"], string> = {
  joining: "Joining the call…",
  connecting: "Connecting… the AI assistant is handing over",
  live: "Live with caller",
  ended: "Call ended",
};

function useElapsed(since: number | null): string {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!since) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [since]);
  if (!since) return "";
  const secs = Math.floor((Date.now() - since) / 1000);
  return `${String(Math.floor(secs / 60)).padStart(2, "0")}:${String(secs % 60).padStart(2, "0")}`;
}

/** Call controls + the AI conversation and what the AI understood, shown in the business workspace. */
export function LiveCallPanel() {
  const { active, muted, toggleMute, endCall, dismiss, refreshContext } = useReceptionistCall();
  const [confirmEnd, setConfirmEnd] = useState(false);
  const elapsed = useElapsed(active?.status === "live" ? active.liveSince : null);

  // Pick up details the AI saved just before the handoff.
  useEffect(() => {
    if (active?.status === "connecting" || active?.status === "live") void refreshContext().catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active?.status]);

  if (!active) return null;
  const { context } = active;
  const statusColor =
    active.status === "live" ? "bg-emerald-500" : active.status === "ended" ? "bg-slate-400" : "bg-amber-400 animate-pulse";

  return (
    <div className="space-y-4">
      <section className="card overflow-hidden" aria-label="Live call">
        <div className="flex flex-wrap items-center justify-between gap-3 bg-slate-900 px-5 py-4 text-white">
          <div className="flex items-center gap-3">
            <span className={`h-3 w-3 rounded-full ${statusColor}`} aria-hidden="true" />
            <div>
              <div className="font-semibold" data-testid="live-call-status">
                {STATUS_TEXT[active.status]}
              </div>
              <div className="text-xs text-slate-300">
                {context.customer_phone_number}
                {elapsed && <span data-testid="live-call-timer"> · {elapsed}</span>}
              </div>
            </div>
          </div>
          {active.status !== "ended" ? (
            <div className="flex gap-2">
              <button
                type="button"
                className="btn bg-slate-700 px-3 py-1.5 text-white hover:bg-slate-600"
                onClick={toggleMute}
                disabled={active.status !== "live"}
                aria-pressed={muted}
              >
                {muted ? "Unmute" : "Mute"}
              </button>
              <button type="button" className="btn-danger px-3 py-1.5" onClick={() => setConfirmEnd(true)}>
                End call
              </button>
            </div>
          ) : (
            <button type="button" className="btn-secondary px-3 py-1.5" onClick={dismiss}>
              Close
            </button>
          )}
        </div>
        {active.status === "ended" && active.endedReason && (
          <p role="status" className="border-b border-slate-100 bg-amber-50 px-5 py-2 text-sm text-amber-800" data-testid="call-ended-banner">
            {active.endedReason}
          </p>
        )}
        <dl className="grid grid-cols-2 gap-3 px-5 py-4 text-sm" aria-label="Caller details">
          <Detail label="Name" value={context.customer_name} />
          <Detail label="Phone" value={context.customer_phone ?? context.customer_phone_number} />
          <Detail label="Email" value={context.customer_email} />
          <Detail label="Preferred language" value={context.preferred_language ? languageName(context.preferred_language) : null} />
        </dl>
        <div className="px-5 pb-4">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">AI understanding of the concern</div>
          <p className="mt-1 rounded-lg bg-indigo-50 p-3 text-sm text-indigo-900" data-testid="call-concern">
            {context.customer_concern ?? context.handoff_reason ?? "No summary yet"}
          </p>
        </div>
      </section>

      <section className="card p-5" aria-label="AI conversation">
        <h2 className="text-base font-semibold">Conversation with the AI assistant</h2>
        {context.transcript.length === 0 ? (
          <p className="mt-2 text-sm text-slate-500">No transcript yet.</p>
        ) : (
          <ol className="mt-3 max-h-72 space-y-2 overflow-y-auto" data-testid="call-transcript">
            {context.transcript.map((entry) => (
              <li key={entry.seq} className={`flex ${entry.speaker === "customer" ? "justify-end" : "justify-start"}`}>
                <span
                  className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm ${
                    entry.speaker === "customer" ? "bg-indigo-600 text-white" : "bg-slate-100 text-slate-800"
                  }`}
                >
                  <span className="mb-0.5 block text-[10px] uppercase tracking-wide opacity-70">
                    {entry.speaker === "customer" ? "Caller" : "AI assistant"}
                  </span>
                  {entry.text}
                </span>
              </li>
            ))}
          </ol>
        )}
      </section>

      <ConfirmDialog
        open={confirmEnd}
        title="End this call?"
        message="The caller will be disconnected."
        confirmLabel="End call"
        cancelLabel="Keep talking"
        onConfirm={() => {
          setConfirmEnd(false);
          void endCall();
        }}
        onCancel={() => setConfirmEnd(false)}
      />
    </div>
  );
}

function Detail({ label, value }: { label: string; value: string | null | undefined }) {
  return (
    <div>
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="font-medium text-slate-800" data-testid={`caller-${label.toLowerCase().replace(/\s+/g, "-")}`}>
        {value || "—"}
      </dd>
    </div>
  );
}
