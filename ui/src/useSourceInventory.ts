import { useEffect, useRef, useState } from "react";
import { api, type Child, type Page, type Session } from "./api";
import { collectSources, withEarliestSourceTime, type SessionSource } from "./sessionSources";
import type { FamilySource } from "./useFamilyResources";

const REFRESH_DELAY = 1000;

function sessionRevision(session?: Session) {
  // The family suffix tracks descendants independently of this thread's history.
  return session?.revision?.replace(/:family:[0-9a-f]{16}$/, "") ?? (session ? `${session.updated_at}:${session.status}` : undefined);
}

interface Scan {
  cursor?: string;
  revision?: string;
  origin?: string;
  sources: Map<string, SessionSource>;
  visited: Set<string>;
  finished: boolean;
  headItem?: string;
  earlierHead?: string;
  error?: string;
}

export function useSourceInventory(sessionId: string | undefined, children: Child[], sessions: Session[]) {
  const scans = useRef(new Map<string, Scan>());
  const [, redraw] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const refresh = useRef<(() => void) | null>(null);
  const byId = new Map(sessions.map(session => [session.id, session]));
  const metadata = useRef(byId);
  metadata.current = byId;
  const parents = new Map(children.map(child => [child.thread_id, child]));
  const ids: string[] = [];
  if (sessionId) {
    ids.push(sessionId);
    for (let i = 0; i < ids.length; i++) {
      for (const child of children) {
        if (child.parent_id === ids[i] && !ids.includes(child.thread_id)) ids.push(child.thread_id);
      }
    }
  }
  const scope = JSON.stringify(ids.length ? [ids[0], ...ids.slice(1).sort()] : ids);
  const revisions = JSON.stringify(ids.map(id => sessionRevision(byId.get(id))));

  useEffect(() => {
    const scopedIds: string[] = JSON.parse(scope);
    if (!scopedIds.length) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let reading = false;
    const revisionOf = (id: string) => sessionRevision(metadata.current.get(id));

    for (const id of scopedIds) {
      const scan = scans.current.get(id);
      if (!scan) {
        scans.current.set(id, { sources: new Map(), visited: new Set(), finished: false, revision: revisionOf(id) });
      } else if (scan.revision === revisionOf(id)) {
        scan.error = undefined;
      }
    }

    const needsRead = (id: string) => {
      const scan = scans.current.get(id)!;
      return (!scan.finished && !scan.error) || scan.revision !== revisionOf(id);
    };
    const schedule = () => {
      if (signal.aborted || reading || timer !== undefined || !scopedIds.some(needsRead)) return;
      timer = setTimeout(() => {
        timer = undefined;
        void readPages();
      }, REFRESH_DELAY);
    };

    async function readPages() {
      const queue = scopedIds.filter(needsRead);
      if (!queue.length) return;
      reading = true;
      for (const id of queue) {
        const scan = scans.current.get(id)!;
        if (scan.revision !== revisionOf(id) && (scan.finished || scan.error)) {
          scan.cursor = undefined;
          scan.visited.clear();
          scan.finished = false;
          scan.earlierHead = scan.headItem;
          scan.headItem = undefined;
        }
        scan.error = undefined;
        if (!scan.cursor) scan.revision = revisionOf(id);
      }
      redraw(value => value + 1);

      try {
        while (!signal.aborted && queue.length) {
          const id = queue.shift()!;
          const scan = scans.current.get(id)!;
          const query = new URLSearchParams({ view: "inventory" });
          if (scan.cursor) query.set("cursor", scan.cursor);
          try {
            const page = await api<Page>("/api/sessions/" + encodeURIComponent(id) + "/sources?" + query, undefined, signal);
            if (signal.aborted) return;
            if (scan.origin && page.source !== scan.origin) {
              scan.sources.clear();
              scan.earlierHead = undefined;
              scan.headItem = undefined;
            }
            scan.origin = page.source;
            const found = collectSources(page.items);
            const overlap = scan.earlierHead && page.items.some(item => item.id === scan.earlierHead);
            scan.headItem ??= page.items.at(-1)?.id;
            for (const source of found) {
              const previous = scan.sources.get(source.id);
              const preferred = scan.cursor ? previous : undefined;
              scan.sources.set(source.id, preferred ? withEarliestSourceTime(preferred, source) : withEarliestSourceTime(source, previous));
            }
            const next = page.next_cursor;
            if (next && (next === scan.cursor || scan.visited.has(next))) {
              scan.error = "Codex repeated an earlier sources page.";
            } else if (!next || overlap) {
              scan.finished = true;
              scan.visited.clear();
            } else {
              if (scan.cursor) scan.visited.add(scan.cursor);
              scan.cursor = next;
              queue.push(id);
            }
            if (found.length || scan.finished || scan.error) redraw(value => value + 1);
          } catch (failure) {
            if (signal.aborted) return;
            scan.error = failure instanceof Error ? failure.message : String(failure);
            redraw(value => value + 1);
          }
          if (queue.length) await new Promise(resolve => setTimeout(resolve, 40));
        }
      } finally {
        reading = false;
        schedule();
      }
    }

    refresh.current = schedule;
    void readPages();
    return () => {
      controller.abort();
      clearTimeout(timer);
      refresh.current = null;
    };
  }, [scope, attempt]);

  useEffect(() => { refresh.current?.(); }, [revisions]);

  const collected: FamilySource[] = [];
  const errors = new Set<string>();
  let loading = false;
  for (const id of ids) {
    const scan = scans.current.get(id);
    if (!scan || !scan.finished && !scan.error) loading = true;
    if (scan?.error) errors.add(scan.error);
    const sessionName = parents.get(id)?.name ?? byId.get(id)?.title;
    for (const source of scan?.sources.values() ?? []) {
      collected.push({ ...source, id: id + ":" + source.id, sessionId: id, sessionName });
    }
  }
  return { sources: collected, loading, error: [...errors].join("; "), retry: () => setAttempt(value => value + 1) };
}
