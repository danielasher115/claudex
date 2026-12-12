import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Session, type Snapshot } from "./api";
import { orderSessions } from "./sessionOrder";

type SessionChanges = { changed?: Session[]; removed?: string[]; connection?: Snapshot["connection"] };
type SessionFeed = Snapshot & Pick<ReturnType<typeof orderSessions>, "positions">;

export function useSessionFeed() {
  const [snapshot, setSnapshot] = useState<SessionFeed | null>(null);
  const [error, setError] = useState("");
  const [attempt, reconnect] = useState(0);
  const live = useRef(false);
  const pending = useRef<AbortController | null>(null);

  const accept = useCallback((data: Snapshot) => {
    const now = Date.now() / 1000;
    setSnapshot(previous => ({ ...orderSessions(data.sessions, previous?.positions ?? new Map(), now), connection: data.connection }));
    setError("");
  }, []);

  const refresh = useCallback(async () => {
    if (live.current || pending.current) return;
    const request = new AbortController();
    pending.current = request;
    try {
      const data = await api<Snapshot>("/api/sessions", undefined, request.signal);
      if (!live.current && !request.signal.aborted) accept(data);
    } catch (failure) {
      if (!request.signal.aborted) setError((failure as Error).message);
    } finally {
      if (pending.current === request) pending.current = null;
    }
  }, [accept]);

  useEffect(() => {
    const events = new EventSource("/api/events");
    let retry: number | undefined;
    const parseError = () => {
      live.current = false;
      events.close();
      setError("Could not read the live session feed. Reconnecting...");
      retry = window.setTimeout(() => reconnect(previous => previous + 1), 2000);
    };
    events.onmessage = event => {
      try {
        const data: Snapshot = JSON.parse(event.data);
        if (!Array.isArray(data.sessions) || !data.connection) throw new Error("Invalid session snapshot");
        live.current = true;
        pending.current?.abort();
        accept(data);
      } catch {
        parseError();
      }
    };
    events.addEventListener("sessions-changed", (event: MessageEvent<string>) => {
      if (!live.current) return;
      try {
        const { changed, removed, connection }: SessionChanges = JSON.parse(event.data);
        if ((changed !== undefined && !Array.isArray(changed)) || (removed !== undefined && !Array.isArray(removed))) {
          throw new Error("Invalid session changes");
        }
        const now = Date.now() / 1000;
        setSnapshot(previous => {
          if (!previous) return null;
          const status = connection ?? previous.connection;
          if (!changed?.length && !removed?.length) return { ...previous, connection: status };
          const sessions = new Map(previous.sessions.map(session => [session.id, session]));
          for (const id of removed ?? []) sessions.delete(id);
          for (const session of changed ?? []) sessions.set(session.id, session);
          return { ...orderSessions([...sessions.values()], previous.positions, now), connection: status };
        });
      } catch {
        parseError();
      }
    });
    events.onerror = () => {
      live.current = false;
      setError("Connection interrupted. Your drafts are saved. Reconnecting...");
    };
    return () => {
      window.clearTimeout(retry);
      events.close();
      live.current = false;
      pending.current?.abort();
      pending.current = null;
    };
  }, [accept, attempt]);

  return { snapshot, error, refresh };
}
