import {
  LiveKitRoom,
  RoomAudioRenderer,
  useConnectionState,
  useLocalParticipant,
  useRemoteParticipants,
  useTranscriptions,
} from "@livekit/components-react";
import { ConnectionState, ParticipantKind } from "livekit-client";
import { useEffect, useRef, useState } from "react";
import { PhoneIcon } from "../../components/Layout";
import { apiFetch } from "../../lib/api";
import { formatPhone } from "../../lib/types";

export interface StartedCall {
  callId: string;
  roomName: string;
  serverUrl: string;
  participantToken: string;
  customerAccessToken: string;
  businessName: string;
  customerPhoneNumber?: string;
  businessPhoneNumber?: string;
}

interface CallStatus {
  state: string;
  receptionist_name: string | null;
  end_reason?: string | null;
}

export function CallScreen({ call, onClose }: { call: StartedCall; onClose: () => void }) {
  const [ended, setEnded] = useState<string | null>(null);
  const [mediaError, setMediaError] = useState<string | null>(null);

  async function hangUp() {
    try {
      await apiFetch(`/api/calls/${call.callId}/hangup`, {
        method: "POST",
        anonymous: true,
        headers: { "X-Call-Token": call.customerAccessToken },
      });
    } catch {
      // the call may already be over; the UI still returns to the simulator
    }
    setEnded("You hung up.");
  }

  if (ended) {
    return (
      <div className="mx-auto mt-10 max-w-md text-center">
        <div className="card p-8">
          <h1 className="text-xl font-semibold">Call ended</h1>
          <p className="mt-2 text-slate-600">{ended}</p>
          <button type="button" className="btn-primary mt-6" onClick={onClose}>
            Back to the simulator
          </button>
        </div>
      </div>
    );
  }

  return (
    <LiveKitRoom
      serverUrl={call.serverUrl}
      token={call.participantToken}
      connect
      audio
      video={false}
      onMediaDeviceFailure={() => setMediaError("Microphone access failed. Allow microphone access and try again.")}
      onDisconnected={() => setEnded((current) => current ?? "The call was disconnected.")}
      className="mx-auto max-w-3xl"
    >
      <RoomAudioRenderer />
      <InCall
        call={call}
        mediaError={mediaError}
        onHangUp={() => void hangUp()}
        onEnded={(reason) => setEnded((current) => current ?? reason)}
      />
    </LiveKitRoom>
  );
}

function useCallStatus(call: StartedCall): CallStatus | null {
  const [status, setStatus] = useState<CallStatus | null>(null);
  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        const s = await apiFetch<CallStatus>(`/api/calls/${call.callId}/status`, {
          anonymous: true,
          headers: { "X-Call-Token": call.customerAccessToken },
        });
        if (alive) setStatus(s);
      } catch {
        /* transient */
      }
    };
    void poll();
    const timer = setInterval(poll, 2000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [call.callId, call.customerAccessToken]);
  return status;
}

function useTimer(running: boolean): string {
  const start = useRef<number | null>(null);
  const [, force] = useState(0);
  useEffect(() => {
    if (!running) return;
    start.current ??= Date.now();
    const t = setInterval(() => force((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [running]);
  if (!start.current) return "00:00";
  const secs = Math.floor((Date.now() - start.current) / 1000);
  return `${String(Math.floor(secs / 60)).padStart(2, "0")}:${String(secs % 60).padStart(2, "0")}`;
}

const END_MESSAGES: Record<string, string> = {
  completed_by_receptionist: "The receptionist ended the call.",
  receptionist_disconnected: "The receptionist lost their connection. The call has ended.",
  agent_disconnected: "The assistant lost its connection. The call has ended.",
  max_duration: "The call reached its maximum duration.",
};

function InCall({
  call,
  mediaError,
  onHangUp,
  onEnded,
}: {
  call: StartedCall;
  mediaError: string | null;
  onHangUp: () => void;
  onEnded: (reason: string) => void;
}) {
  const connection = useConnectionState();
  const remotes = useRemoteParticipants();
  const { localParticipant, isMicrophoneEnabled } = useLocalParticipant();
  const status = useCallStatus(call);
  const transcriptions = useTranscriptions();
  const connected = connection === ConnectionState.Connected;
  const timer = useTimer(connected);

  // The server is the authority on whether the call is over: leave the room as soon as it says so, even if the
  // LiveKit room deletion did not reach this browser.
  useEffect(() => {
    if (status?.state === "ended") onEnded(END_MESSAGES[status.end_reason ?? ""] ?? "The call has ended.");
  }, [status?.state, status?.end_reason, onEnded]);

  const agent = remotes.find((p) => p.kind === ParticipantKind.AGENT);
  const receptionist = remotes.find((p) => p.identity.startsWith("receptionist-"));

  let statusText = "Connecting…";
  if (connected) {
    if (receptionist && !agent) statusText = `Speaking with ${receptionist.name || "a receptionist"}`;
    else if (status && ["offered", "joining", "human_connecting"].includes(status.state)) statusText = "Waiting for a receptionist…";
    else if (agent) statusText = "Connected to AI assistant";
    else statusText = "Ringing…";
  }

  return (
    <div className="card mt-4 overflow-hidden" data-testid="in-call">
      <div className="bg-slate-900 px-6 py-8 text-center text-white">
        <div className="text-sm uppercase tracking-widest text-slate-400">{call.businessName}</div>
        <div className="mt-1 font-mono text-lg">{call.businessPhoneNumber ? formatPhone(call.businessPhoneNumber) : ""}</div>
        <div className="mt-4 text-xl font-semibold" data-testid="call-status" aria-live="polite">
          {statusText}
        </div>
        <div className="mt-1 font-mono text-slate-300" data-testid="call-timer">
          {timer}
        </div>
        <div className="mt-6 flex items-center justify-center gap-4">
          <button
            type="button"
            className="btn rounded-full bg-slate-700 px-5 py-3 text-white hover:bg-slate-600"
            onClick={() => void localParticipant.setMicrophoneEnabled(!isMicrophoneEnabled)}
            aria-pressed={!isMicrophoneEnabled}
          >
            {isMicrophoneEnabled ? "Mute" : "Unmute"}
          </button>
          <button
            type="button"
            className="flex h-14 w-14 items-center justify-center rounded-full bg-rose-600 text-white shadow-lg hover:bg-rose-700"
            onClick={onHangUp}
            aria-label="Hang up"
          >
            <PhoneIcon className="h-6 w-6 rotate-[135deg]" />
          </button>
        </div>
        {mediaError && (
          <p role="alert" className="mt-4 rounded-lg bg-rose-500/20 px-3 py-2 text-sm text-rose-100">
            {mediaError}
          </p>
        )}
      </div>

      <div className="grid gap-0 sm:grid-cols-[1fr_14rem]">
        <section aria-label="Live transcript" className="max-h-80 overflow-y-auto p-5">
          <h2 className="mb-3 text-sm font-semibold text-slate-700">Live transcript</h2>
          {transcriptions.length === 0 ? (
            <p className="text-sm text-slate-500">The conversation will appear here.</p>
          ) : (
            <ul className="space-y-2" data-testid="transcript">
              {transcriptions.map((t) => {
                const mine = t.participantInfo.identity === localParticipant.identity;
                return (
                  <li key={t.streamInfo.id} className={`flex ${mine ? "justify-end" : "justify-start"}`}>
                    <span
                      className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm ${
                        mine ? "bg-indigo-600 text-white" : "bg-slate-100 text-slate-800"
                      }`}
                    >
                      {t.text}
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
        <aside className="border-t border-slate-100 p-5 text-sm sm:border-l sm:border-t-0" aria-label="Participants">
          <h2 className="mb-3 font-semibold text-slate-700">On the call</h2>
          <ul className="space-y-1" data-testid="participants">
            <li>You ({call.customerPhoneNumber ? formatPhone(call.customerPhoneNumber) : "caller"})</li>
            {remotes.map((p) => (
              <li key={p.identity}>
                {p.kind === ParticipantKind.AGENT ? "AI assistant" : p.name || p.identity}
              </li>
            ))}
          </ul>
        </aside>
      </div>
    </div>
  );
}
