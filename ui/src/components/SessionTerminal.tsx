import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Plus, SquareTerminal, Trash2 } from "lucide-react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import { api } from "../api";
import { Dialog, Loading } from "./shared";

interface Shell { id: string; command: string }

function Console({ url, close }: { url: string; close: () => void }) {
  const host = useRef<HTMLDivElement>(null);
  const [state, setState] = useState("Connecting…");
  useEffect(() => {
    const element = host.current!;
    const terminal = new Terminal({
      fontFamily: "Consolas, 'Liberation Mono', monospace", fontSize: 14, cursorBlink: true,
      theme: { background: "#101113", foreground: "#eceeef", cursor: "#63deb3" },
    });
    const fit = new FitAddon();
    terminal.loadAddon(fit);
    terminal.open(element);
    const endpoint = new URL(url, window.location.href);
    endpoint.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(endpoint);
    socket.binaryType = "arraybuffer";
    const resize = () => {
      fit.fit();
      if (socket.readyState === WebSocket.OPEN) socket.send(`${terminal.cols}x${terminal.rows}`);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    socket.onopen = () => {
      setState("Connected");
      resize();
      terminal.focus();
    };
    socket.onmessage = event => terminal.write(new Uint8Array(event.data));
    socket.onclose = () => setState("Disconnected");
    const encoder = new TextEncoder();
    terminal.onData(data => {
      if (socket.readyState === WebSocket.OPEN) socket.send(encoder.encode(data));
    });
    return () => {
      observer.disconnect();
      socket.onopen = socket.onmessage = socket.onclose = null;
      socket.close();
      terminal.dispose();
    };
  }, [url]);
  return <>
    <div className="min-h-0 flex-1 bg-[#101113] p-3" ref={host} />
    <div className="flex items-center gap-3 border-t border-line px-5 py-2 text-xs text-muted">
      <span role="status">{state}</span>
      <span className="ml-auto hidden sm:block">Detaching keeps this terminal running.</span>
      <button className="secondary-button ml-auto sm:ml-0" onClick={close}>{state === "Disconnected" ? "Back" : "Detach"}</button>
    </div>
  </>;
}

export function SessionTerminal({ sessionId, cwd, close, initialCommand }: {
  sessionId: string; cwd: string; close: () => void; initialCommand?: string;
}) {
  const base = `/api/sessions/${encodeURIComponent(sessionId)}`;
  const [shells, setShells] = useState<Shell[]>([]);
  const [native, setNative] = useState<{keep: boolean; can_keep: boolean; interactive: boolean}>();
  const [attached, setAttached] = useState<string>();
  const [confirm, setConfirm] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState(initialCommand);
  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const info = await api<NonNullable<typeof native>>(`${base}/background-shells`, undefined, signal);
      if (!signal?.aborted) setNative(info);
      if (info.interactive) {
        const list = await api<{terminals: Shell[]}>(`${base}/terminals`, { action: "list" }, signal);
        if (!signal?.aborted) setShells(list.terminals);
      }
    } catch (err) {
      if (!signal?.aborted) setError(String(err));
    }
  }, [base]);
  useEffect(() => {
    if (attached) return;
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [attached, refresh]);
  const change = async (action: "create" | "close" | "keep", id?: string) => {
    setBusy(true);
    setError("");
    try {
      if (action === "keep" && native) {
        const updated = await api<{keep: boolean}>(`${base}/keep-shells`, { enabled: !native.keep });
        setNative({ ...native, keep: updated.keep });
      } else if (action === "create") {
        const opened = await api<Shell>(`${base}/terminals`, { action, command: draft?.trim() });
        setDraft(undefined);
        setAttached(opened.id);
      } else if (action === "close") {
        await api(`${base}/terminals`, { action, id });
        setConfirm(undefined);
        await refresh();
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };
  return <Dialog title={attached ? "Workspace terminal" : "Terminals"} subtitle={cwd} close={close}
    className={attached ? "changes-dialog" : "!w-[min(540px,94vw)]"}
    onKeyDown={event => event.stopPropagation()}
    actions={attached && <button className="icon-button" title="Back to terminals" aria-label="Back to terminals" onClick={() => setAttached(undefined)}><ArrowLeft className="size-4" /></button>}>
    {attached ? <Console url={`${base}/terminals/${attached}`} close={() => setAttached(undefined)} /> :
    <div className="space-y-5 p-5 text-sm">
      {!native && !error && <Loading label="Loading terminals" />}
      {native?.can_keep && <label className="flex cursor-pointer items-start gap-4 border-b border-line pb-4">
        <span className="flex-1 font-medium">Keep Codex shells alive
          <span className="mt-1 block text-xs font-normal leading-relaxed text-muted">Keep this agent and its MCP servers loaded while a background shell is running. Native shells are view-only.</span>
        </span>
        <input type="checkbox" role="switch" className="mt-1 size-4 accent-emerald-500" checked={native.keep} disabled={busy} onChange={() => void change("keep")} />
      </label>}
      {native?.interactive && <>
        <div>
          <h3 className="font-medium">Persistent terminals</h3>
          <p className="mt-1 text-xs leading-relaxed text-muted">These shells run as your local user in this workspace. You can detach and return after the agent finishes.</p>
        </div>
        {shells.length > 0 && <div className="max-h-56 overflow-y-auto">
          {shells.map((shell, index) => <div key={shell.id} className="flex items-center gap-2 border-b border-line py-2">
            <SquareTerminal className="size-4 shrink-0 text-muted" />
            <span className="min-w-0 flex-1 truncate font-mono text-xs">{index + 1} · {shell.command}</span>
            {confirm === shell.id ? <>
              <button className="secondary-button" onClick={() => setConfirm(undefined)}>Cancel</button>
              <button className="secondary-button !text-removed-ink" disabled={busy} onClick={() => void change("close", shell.id)}>End terminal</button>
            </> : <>
              <button className="secondary-button" disabled={busy} onClick={() => setAttached(shell.id)}>Attach</button>
              <button className="icon-button" disabled={busy} title="End terminal" aria-label={`End terminal ${index + 1}`} onClick={() => setConfirm(shell.id)}><Trash2 className="size-4" /></button>
            </>}
          </div>)}
        </div>}
        {draft !== undefined && <label className="block text-xs text-muted">Review the command before running it in a new local shell
          <textarea aria-label="Terminal command" rows={4} className="mt-2 block w-full rounded-lg border border-line bg-code p-3 font-mono text-ink" value={draft} onChange={e => setDraft(e.target.value)} />
        </label>}
        <button className="secondary-button" disabled={busy} onClick={() => void change("create")}>
          <Plus className="size-4" />{draft?.trim() ? "Run in new terminal" : "New terminal"}
        </button>
      </>}
      {native && !native.interactive && <p className="text-xs text-muted">Interactive terminals require tmux in the Claudex environment on WSL, Linux or macOS.</p>}
      {error && <p role="alert" className="text-xs text-removed-ink">{error}</p>}
    </div>}
  </Dialog>;
}
