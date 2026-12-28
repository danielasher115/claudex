import { useEffect, useState } from "react";
import { ChevronUp, Terminal, Power } from "lucide-react";
import { api } from "../api";
import "./background-shells.css";

interface Shell { processId: string; itemId: string; command: string; cwd: string; osPid?: number | null; cpuPercent?: number | null; rssKb?: number | null }
interface Pane { id: string; command: string; cwd?: string; osPid?: number; window?: number }
interface Shells { interactive?: boolean; keep?: boolean; can_keep?: boolean; resident?: boolean; terminals?: Pane[]; status: string; items: Shell[]; scope?: string; message?: string; partial?: boolean }

interface Props {
  sessionId: string; enabled?: boolean;
  reviewCommand?: (command: string) => void;
  attach?: (id: string) => void;
}

export function BackgroundShells({ sessionId, enabled = true, reviewCommand, attach }: Props) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ sessionId: string; data: Shells } | null>(null);
  useEffect(() => {
    if (!enabled) { setResult(null); return; }
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const data = await api<Shells>(`/api/sessions/${encodeURIComponent(sessionId)}/background-shells`, undefined, controller.signal);
        if (!controller.signal.aborted) setResult({ sessionId, data });
      } catch {
        if (!controller.signal.aborted) setResult(null);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, 5000);
      }
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [sessionId, enabled, revision]);
  const data = result?.sessionId === sessionId ? result.data : null;
  if (!enabled || !data) return null;
  const shells = data.status === "available" ? data.items : [];
  const panes = data.terminals ?? [];
  const count = shells.length + panes.length;
  const toggle = async () => {
    setSaving(true);
    setError("");
    try {
      const updated = await api<{ keep: boolean }>(`/api/sessions/${encodeURIComponent(sessionId)}/keep-shells`, {enabled: !data.keep});
      setResult({sessionId, data: {...data, keep: updated.keep}});
      setRevision(n => n + 1);
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  };
  const title = data.keep ? "Release the agent and its tools when idle. This can stop background shells."
    : "Keep the original runtime, background shells and MCP servers loaded between turns.";
  return <>
    {data.can_keep && <div className="mb-1.5 flex items-center justify-end gap-2 text-[11px] text-faint">
      {error && <span role="alert" className="text-removed-ink">{error}</span>}
      {data.keep && <span>{data.resident ? "Runtime connected" : "Applies on next turn"}</span>}
      <button type="button" role="switch" aria-checked={Boolean(data.keep)} title={title} disabled={saving}
        className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-2 py-1 hover:bg-hover aria-checked:text-ink disabled:opacity-50"
        onClick={() => void toggle()}>
        <Power className="size-3.5" />Keep alive
        <span className={`flex h-3.5 w-6 items-center rounded-full p-0.5 ${data.keep ? "justify-end bg-emerald-600" : "bg-faint/50"}`}>
          <span className="size-2.5 rounded-full bg-white shadow-sm" />
        </span>
      </button>
    </div>}
    {count > 0 && <details className="background-shells group text-xs">
    <summary className="flex cursor-pointer list-none items-center gap-2 rounded-t-2xl px-3 py-2 text-muted outline-none hover:text-ink focus-visible:ring-2 focus-visible:ring-faint">
      <Terminal className="size-3.5 shrink-0" />
      <span className="min-w-0 flex-1">{count}{data.partial ? "+" : ""} background shell{count === 1 && !data.partial ? "" : "s"}</span>

      <ChevronUp className="size-3.5 shrink-0 transition-transform group-open:rotate-180 motion-reduce:transition-none" />
    </summary>
    <div className="max-h-64 space-y-3 overflow-auto border-t border-line px-3 py-2">
      {panes.map(pane => <div key={pane.id} className="flex items-center gap-3">
        <Terminal className="size-4 shrink-0 text-muted" />
        <div className="min-w-0 flex-1">
          <p className="truncate font-mono text-xs">{pane.command}{pane.window !== undefined && <span className="ml-2 text-faint">Window {pane.window}</span>}</p>
          {pane.cwd && <p title={pane.cwd} className="truncate text-[10px] text-faint">{pane.cwd}</p>}
        </div>
        {attach && <button type="button" className="secondary-button" onClick={() => attach(pane.id)}>Attach</button>}
      </div>)}
      {shells.length > 0 && <p className="text-[11px] leading-relaxed text-faint">{data.scope ?? "Background terminals reported by the connected Codex runtime for this session."}</p>}
      {data.message && shells.length > 0 && <p className="text-[11px] text-faint">{data.message}</p>}
      {shells.map(shell => <div key={shell.processId} className="space-y-1.5">
        <pre className="whitespace-pre-wrap break-words font-mono text-[11px] text-ink">{shell.command}</pre>
        <p className="break-all font-mono text-[10px] text-faint">{shell.cwd}</p>
        <p className="flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-faint">
          {data.interactive && reviewCommand && <button type="button" className="text-ink hover:underline" onClick={() => reviewCommand(shell.command)}>Review in new terminal</button>}
          <span>Running</span><span>Shell {shell.processId}</span>
          {shell.osPid != null && <span>PID {shell.osPid}</span>}
          {shell.cpuPercent != null && <span>CPU {shell.cpuPercent.toLocaleString(undefined, { maximumFractionDigits: 1 })}%</span>}
          {shell.rssKb != null && <span>{(shell.rssKb / 1024).toLocaleString(undefined, { maximumFractionDigits: 1 })} MB</span>}
        </p>
      </div>)}
    </div>
    </details>}
  </>;
}
