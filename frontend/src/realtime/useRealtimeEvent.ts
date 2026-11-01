import { useContext, useEffect, useRef } from "react";
import { RealtimeContext, type RealtimeHandler } from "./RealtimeContext";

/** Subscribe to a server-pushed event type for the lifetime of the component. */
export function useRealtimeEvent(type: string, handler: RealtimeHandler) {
  const { subscribe } = useContext(RealtimeContext);
  const handlerRef = useRef(handler);
  handlerRef.current = handler;

  useEffect(() => subscribe(type, (event) => handlerRef.current(event)), [subscribe, type]);
}

export function useRealtimeStatus() {
  return useContext(RealtimeContext).status;
}
