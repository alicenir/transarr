import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, type Line, type LogEntry, type Req, type Status } from "./api";

export interface LiveEvents {
  "request.progress": Req & { phase: string | null };
  "request.created": Req;
  "request.deleted": { id: number | null };
  "request.line": Pick<Line, "position" | "start_ms" | "end_ms" | "source" | "target" | "status" | "service_name" | "flag_reason"> & { request_id: number };
  "active.count": { count: number };
  "task.state": { name: string; status: string; message: string };
  "library.changed": { kind: "movies" | "shows" };
  "batch.changed": { id: number; status: string };
  "queue.changed": { paused: boolean };
  "folders.changed": object;
  "sync.progress": { kind: "movies" | "shows" | "folders"; done: number; total: number };
  "leftovers.changed": object;
  "checkup.changed": { found: number };
  "arrivals.changed": object;
  "timing.match": { path: string; movie_id: number | null; episode_id: number | null; title: string; ok: boolean; changed: boolean; text: string; kept_id?: number | null; request_id?: number };
  "log.entry": LogEntry & { open_failures: number };
  "log.resolved": { open_failures: number };
  /** Sent locally after a dropped connection comes back: anything may have changed meanwhile. */
  reconnected: null;
}
type Handler = (type: keyof LiveEvents, data: never) => void;
const Ctx = createContext<{ on: (h: Handler) => () => void; active: number; failures: number; connected: boolean } | null>(null);

export function LiveProvider({ children }: { children: ReactNode }) {
  const handlers = useRef(new Set<Handler>());
  const [active, setActive] = useState(0);
  const [failures, setFailures] = useState(0);
  const [connected, setConnected] = useState(true);
  useEffect(() => {
    let ws: WebSocket | null = null;
    let timer = 0, tries = 0, closed = false, opened = false;
    const emit = (type: string, data: unknown) => handlers.current.forEach((h) => h(type as keyof LiveEvents, data as never));
    const connect = () => {
      ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws`);
      ws.onopen = () => {
        tries = 0;
        void api.get<Status>("/status").then((s) => { setFailures(s.open_failures); setActive(s.active); }).catch(() => undefined);
        setConnected(true);
        if (opened) emit("reconnected", null);
        opened = true;
      };
      ws.onmessage = (m) => {
        const { type, data } = JSON.parse(m.data);
        if (type === "active.count") setActive(data.count);
        if (type === "log.entry" || type === "log.resolved") setFailures(data.open_failures);
        emit(type, data);
      };
      ws.onclose = () => {
        if (closed) return;
        if (++tries > 1) setConnected(false); // one quick blip isn't worth a warning
        timer = window.setTimeout(connect, Math.min(15000, 500 * 2 ** tries));
      };
    };
    connect();
    return () => { closed = true; clearTimeout(timer); ws?.close(); };
  }, []);
  const value = useMemo(() => ({ on: (h: Handler) => { handlers.current.add(h); return () => void handlers.current.delete(h); }, active, failures, connected }), [active, failures, connected]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
export function useLiveStatus() { return useContext(Ctx)!; }

/** Subscribe to some live events. The handler may close over fresh state. */
export function useLive(map: { [K in keyof LiveEvents]?: (d: LiveEvents[K]) => void }) {
  const { on } = useContext(Ctx)!;
  const ref = useRef(map);
  ref.current = map;
  useEffect(() => on((type, data) => (ref.current[type] as ((d: unknown) => void) | undefined)?.(data)), [on]);
}
/** Collapse bursts of events into one call. */
export function useDebounced(fn: () => void, ms = 500) {
  const ref = useRef(fn);
  ref.current = fn;
  const t = useRef(0);
  useEffect(() => () => clearTimeout(t.current), []);
  return useMemo(() => () => { clearTimeout(t.current); t.current = window.setTimeout(() => ref.current(), ms); }, [ms]);
}
