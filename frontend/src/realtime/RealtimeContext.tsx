import { createContext } from "react";

export type RealtimeStatus = "offline" | "connecting" | "online";

export interface RealtimeEvent {
  type: string;
  [key: string]: unknown;
}

export type RealtimeHandler = (event: RealtimeEvent) => void;

export interface RealtimeContextValue {
  status: RealtimeStatus;
  subscribe: (type: string, handler: RealtimeHandler) => () => void;
}

/** Default: no live connection (pages still work, they just don't receive pushes). */
export const RealtimeContext = createContext<RealtimeContextValue>({
  status: "offline",
  subscribe: () => () => {},
});
