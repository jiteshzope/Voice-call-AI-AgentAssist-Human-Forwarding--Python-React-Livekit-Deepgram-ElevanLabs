import { useEffect, useState } from "react";
import { PhoneIcon } from "../components/Layout";
import { LANGUAGES, languageName } from "../lib/languages";
import { useReceptionistCall, type Offer } from "./ReceptionistCallContext";

/** Repeating two-tone ring using Web Audio; silently does nothing if the browser blocks audio. */
function useRingTone(active: boolean) {
  useEffect(() => {
    if (!active || typeof window.AudioContext === "undefined") return;
    let ctx: AudioContext | null = null;
    try {
      ctx = new AudioContext();
    } catch {
      return;
    }
    const ring = () => {
      if (!ctx || ctx.state === "closed") return;
      for (const [offset, freq] of [[0, 880], [0.25, 660], [0.5, 880], [0.75, 660]] as const) {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.frequency.value = freq;
        gain.gain.value = 0.15;
        osc.connect(gain).connect(ctx.destination);
        osc.start(ctx.currentTime + offset);
        osc.stop(ctx.currentTime + offset + 0.2);
      }
    };
    ring();
    const timer = setInterval(ring, 2500);
    return () => {
      clearInterval(timer);
      void ctx?.close();
    };
  }, [active]);
}

export function secondsLeft(offer: Offer, now: number): number | null {
  if (!offer.offer_expires_at) return null;
  return Math.max(0, Math.round((new Date(offer.offer_expires_at).getTime() - now) / 1000));
}

export function IncomingCallOverlay() {
  const { offer, accept, decline, notice, active, dismiss } = useReceptionistCall();
  const [now, setNow] = useState(Date.now());
  const [busy, setBusy] = useState(false);
  useRingTone(Boolean(offer));

  useEffect(() => {
    if (!offer) return;
    const t = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(t);
  }, [offer]);

  if (!offer) {
    if (notice && !active) {
      return (
        <div role="status" className="fixed bottom-4 right-4 z-40 flex items-center gap-3 rounded-lg bg-slate-900 px-4 py-3 text-sm text-white shadow-lg">
          {notice}
          <button type="button" className="text-slate-300 hover:text-white" onClick={dismiss} aria-label="Dismiss">
            ×
          </button>
        </div>
      );
    }
    return null;
  }

  const left = secondsLeft(offer, now);
  const language = offer.preferred_language;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
      <div role="alertdialog" aria-labelledby="incoming-title" aria-describedby="incoming-details" className="w-full max-w-md overflow-hidden rounded-2xl bg-white shadow-2xl">
        <div className="bg-gradient-to-br from-indigo-600 to-indigo-800 px-6 py-6 text-center text-white">
          <div className="mx-auto mb-3 flex h-14 w-14 animate-pulse items-center justify-center rounded-full bg-white/20">
            <PhoneIcon className="h-7 w-7" />
          </div>
          <h2 id="incoming-title" className="text-lg font-semibold">
            Incoming call
          </h2>
          <p className="text-indigo-100" data-testid="incoming-business">
            {offer.business_name}
          </p>
        </div>
        <div id="incoming-details" className="space-y-3 px-6 py-5 text-sm">
          <div className="flex items-center justify-between">
            <span className="text-slate-500">Preferred language</span>
            <span className="font-medium" data-testid="incoming-language">
              {language ? `${LANGUAGES[language]?.flag ?? ""} ${languageName(language)}` : "Unknown"}
            </span>
          </div>
          {offer.customer_phone_number && (
            <div className="flex items-center justify-between">
              <span className="text-slate-500">Caller</span>
              <span className="font-mono">{offer.customer_phone_number}</span>
            </div>
          )}
          <div>
            <div className="text-slate-500">What the caller needs (AI summary)</div>
            <p className="mt-1 rounded-lg bg-slate-50 p-3 text-slate-800" data-testid="incoming-concern">
              {offer.customer_concern ?? offer.reason ?? "No summary available"}
            </p>
          </div>
          {left !== null && (
            <p className="text-center text-xs text-slate-500" data-testid="incoming-countdown">
              Offer expires in {left}s
            </p>
          )}
        </div>
        <div className="flex items-center justify-center gap-10 pb-6">
          <button
            type="button"
            aria-label="Decline call"
            disabled={busy}
            onClick={() => void decline()}
            className="flex h-16 w-16 items-center justify-center rounded-full bg-rose-600 text-white shadow-lg transition hover:bg-rose-700"
          >
            <PhoneIcon className="h-7 w-7 rotate-[135deg]" />
          </button>
          <button
            type="button"
            aria-label="Accept call"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await accept();
              } finally {
                setBusy(false);
              }
            }}
            className="flex h-16 w-16 items-center justify-center rounded-full bg-emerald-500 text-white shadow-lg transition hover:bg-emerald-600"
          >
            <PhoneIcon className="h-7 w-7" />
          </button>
        </div>
      </div>
    </div>
  );
}
