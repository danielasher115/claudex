import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import { ChevronRight, CirclePlay, File, FileDiff, FileText, Flower2, GitBranch, Grid2X2, Image, Link2, List, Maximize2, Minimize2, PanelRight, Plus, Video, X } from "lucide-react";
import { ago, exactTime, project, type Child, type Session } from "../api";
import { ChangeCounts } from "./Diff";
import { FileLink, fileLinkName, FileReferenceScope, isLocalFileLink } from "./FileLinks";
import { Select } from "./Select";
import { Loading, Status } from "./shared";
import { SessionView, type SessionResources, type SessionViewProps } from "./SessionView";
import { useDropdownPosition } from "./dropdown";
import { useFamilyResources, type FamilySource } from "../useFamilyResources";
import { useSourceInventory } from "../useSourceInventory";
import { usePreference } from "../preferences";
import { withEarliestSourceTime } from "../sessionSources";
import { exactTime as exactSourceTime, shortDateTime } from "../time";
import { FAMILY_CHANGES_ID, familyRunId, type ChangedFile } from "../changes";

const Changes = lazy(() => import("./Changes").then(module => ({ default: module.Changes })));
const FilePreview = lazy(() => import("./FilePreview").then(module => ({ default: module.FilePreview })));
const SourceImagePreview = lazy(() => import("./FilePreview").then(module => ({ default: module.SourceImagePreview })));
type SourcePreview = { source: FamilySource } | { images: FamilySource[]; index: number };
type OpenSource = (source: FamilySource, images: FamilySource[]) => void;
const tabKinds = ["agents", "sources", "changes", "agent"] as const;
type Tab = { key: string; kind: typeof tabKinds[number]; sessionId: string; runId?: string };
type WorkspaceTabs = { tabs: Tab[]; selected: string | null; maximized: boolean };

function readWorkspaceTabs(key: string): WorkspaceTabs {
  const tabs = new Map<string, Tab>();
  try {
    const saved: Partial<WorkspaceTabs> | null = JSON.parse(localStorage.getItem(key) ?? "null");
    for (const tab of Array.isArray(saved?.tabs) ? saved.tabs : []) {
      if (!tab || !tabKinds.includes(tab.kind) || typeof tab.sessionId !== "string" || !/^[\w-]{1,128}$/.test(tab.sessionId)) continue;
      const key = tab.kind + ":" + tab.sessionId;
      const runId = typeof tab.runId === "string" ? tab.runId : undefined;
      tabs.set(key, { key, kind: tab.kind, sessionId: tab.sessionId, runId });
    }
    const selected = saved?.selected && tabs.has(saved.selected) ? saved.selected : null;
    return { tabs: [...tabs.values()], selected, maximized: Boolean(selected && saved?.maximized === true) };
  } catch {
    return { tabs: [], selected: null, maximized: false };
  }
}
const working = (agent: Child) => agent.status === "active" || agent.status === "starting";
const sessionTitle = (tab: Tab, sessions: Session[], resources: Record<string, SessionResources>) => resources[tab.sessionId]?.session?.title || sessions.find(session => session.id === tab.sessionId)?.title || Object.values(resources).flatMap(value => value.children).find(child => child.thread_id === tab.sessionId)?.name || "Agent";
const tabTitle = (tab: Tab, sessions: Session[], resources: Record<string, SessionResources>, rootId: string) => tab.kind === "agent" ? sessionTitle(tab, sessions, resources) : ({ agents: "Subagents", sources: "Sources", changes: "Changes" }[tab.kind] + (tab.sessionId === rootId ? "" : ` · ${sessionTitle(tab, sessions, resources)}`));
const tabIcon = (kind: Tab["kind"]) => kind === "changes" ? FileDiff : kind === "sources" ? Link2 : kind === "agent" ? Flower2 : GitBranch;

export function SessionWorkspace({ sessions, ...props }: SessionViewProps & { sessions: Session[] }) {
  const [resources, setResources] = useState<Record<string, SessionResources>>({});
  const storageKey = "workspace-tabs:" + props.id;
  const [savedTabs] = useState(() => readWorkspaceTabs(storageKey));
  const [tabs, setTabs] = useState(savedTabs.tabs);
  const [selected, setSelected] = useState(savedTabs.selected);
  const [railPreference, setRail] = usePreference("workspace-resource-card", "auto", ["auto", "open", "closed"]);
  const rail = railPreference === "open" || railPreference === "auto" && window.innerWidth >= 1200;
  const [menu, setMenu] = useState(false);
  const [contextMenu, setContextMenu] = useState<string | null>(null);
  const [dragged, setDragged] = useState<string | null>(null);
  const [maximized, setMaximized] = useState(savedTabs.maximized);
  useLayoutEffect(() => {
    try { localStorage.setItem(storageKey, JSON.stringify({ tabs, selected, maximized })); } catch { /* Keep using the open workspace when storage is unavailable. */ }
  }, [storageKey, tabs, selected, maximized]);
  const [splitPreference, setSplitPreference] = usePreference<string>("workspace-split", "50");
  const [dragSplit, setDragSplit] = useState<number | null>(null);
  const dragWidth = useRef<number | null>(null);
  const split = dragSplit ?? Math.max(30, Math.min(70, Number(splitPreference) || 50));
  const setSplit = (width: number) => setSplitPreference(String(width));
  const finishResize = () => {
    if (dragWidth.current !== null) setSplit(dragWidth.current);
    dragWidth.current = null;
    setDragSplit(null);
    document.body.classList.remove("resizing");
  };
  const [focus, setFocus] = useState<"main" | "dock">(savedTabs.selected ? "dock" : "main");
  const [preview, setPreview] = useState<SourcePreview | null>(null);
  const openSource: OpenSource = (source, images) => {
    const index = images.indexOf(source);
    setPreview(index < 0 ? { source } : { images, index });
  };
  const layout = useRef<HTMLDivElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null), menuElement = useRef<HTMLDivElement>(null);
  const contextTrigger = useRef<HTMLElement>(null), contextElement = useRef<HTMLDivElement>(null);
  const closed = useRef<{ tab: Tab; index: number }[]>([]);
  useDropdownPosition(menuButton, menuElement, menu, { minWidth: 160, align: "end" });
  useDropdownPosition(contextTrigger, contextElement, Boolean(contextMenu), { minWidth: 220, align: "start", anchorKey: contextMenu ?? "" });
  useEffect(() => {
    layout.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.closest<HTMLElement>(".workspace-tab")?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [selected, tabs]);
  useEffect(() => () => document.body.classList.remove("resizing"), []);
  useEffect(() => {
    if (!menu && !contextMenu) return;
    const dismiss = (event: PointerEvent) => {
      if (!(event.target as Element).closest(".workspace-add-tab")) setMenu(false);
      if (!(event.target as Element).closest(".tab-context-menu")) setContextMenu(null);
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [menu, contextMenu]);
  const root = resources[props.id];
  const active = tabs.find(tab => tab.key === selected);
  const inventory = useSourceInventory(active?.kind === "sources" ? active.sessionId : undefined, root?.children ?? [], sessions);
  const family = useFamilyResources({ rootId: props.id, children: root?.children ?? [], sessions, known: resources,
    enabled: Boolean(!active && rail || active?.kind === "changes" || active?.kind === "sources" && !inventory.loading) });
  const agentIds = [...new Set(tabs.map(tab => tab.sessionId).filter(id => id !== props.id))];
  const accept = useCallback((value: SessionResources) => setResources(current => current[value.id] === value ? current : { ...current, [value.id]: value }), []);
  const open = (kind: Tab["kind"], sessionId = props.id, runId?: string) => {
    if (kind === "changes" && sessionId === props.id && runId === undefined) runId = FAMILY_CHANGES_ID;
    const tab = { key: `${kind}:${sessionId}`, kind, sessionId, runId };
    setTabs(current => current.some(value => value.key === tab.key) ? current.map(value => value.key === tab.key && runId !== undefined ? tab : value) : [...current, tab]);
    setSelected(tab.key); setMenu(false); setContextMenu(null); setFocus("dock");
  };
  const openAgent = (id: string) => {
    if (id === props.id) { setSelected(null); setMaximized(false); setFocus("main"); return; }
    open("agent", id);
  };
  const attachSources = (sessionId: string) => {
    openAgent(sessionId);
    resources[sessionId]?.addSources();
  };
  const closeTab = (key: string) => {
    const index = tabs.findIndex(tab => tab.key === key);
    if (index < 0) return;
    closed.current.push({ tab: tabs[index], index });
    const remaining = tabs.filter(tab => tab.key !== key);
    setTabs(remaining);
    if (selected === key) setSelected(remaining[Math.max(0, index - 1)]?.key ?? null);
    if (!remaining.length) { setMaximized(false); setFocus("main"); }
    setContextMenu(null);
  };
  const reopenTab = () => {
    const previous = closed.current.pop();
    if (!previous) return;
    setTabs(current => current.some(tab => tab.key === previous.tab.key) ? current : [...current.slice(0, previous.index), previous.tab, ...current.slice(previous.index)]);
    setSelected(previous.tab.key); setFocus("dock"); setMenu(false); setContextMenu(null);
  };
  const closeGroup = (key: string, rightOnly: boolean) => {
    const index = tabs.findIndex(tab => tab.key === key);
    const removed = tabs.map((tab, index) => ({ tab, index })).filter(value => rightOnly ? value.index > index : value.tab.key !== key);
    closed.current.push(...removed.reverse());
    const remaining = tabs.filter(tab => !removed.some(value => value.tab.key === tab.key));
    setTabs(remaining);
    if (!remaining.some(tab => tab.key === selected)) setSelected(key);
    setContextMenu(null);
  };
  const reorder = (key: string, target: number) => {
    setTabs(current => {
      const index = current.findIndex(tab => tab.key === key);
      if (index < 0 || index === target) return current;
      const next = [...current]; next.splice(Math.max(0, Math.min(next.length - 1, target)), 0, ...next.splice(index, 1));
      return next;
    });
  };
  useEffect(() => {
    const key = (event: globalThis.KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || document.querySelector("dialog[open]")) return;
      if (event.key === "Escape" && (menu || contextMenu)) { event.preventDefault(); setMenu(false); setContextMenu(null); return; }
      const modifier = event.ctrlKey || event.metaKey, fallback = event.altKey && !modifier;
      if (!modifier && !fallback) return;
      const name = event.key.toLowerCase(), index = tabs.findIndex(tab => tab.key === selected);
      if (name === "t") {
        if (event.shiftKey && closed.current.length) { event.preventDefault(); reopenTab(); }
        else if (!event.shiftKey) { event.preventDefault(); if (!active) open("agents"); setMenu(true); }
      } else if (name === "w" && active && !event.shiftKey) { event.preventDefault(); closeTab(active.key); }
      else if (active && (/^[1-9]$/.test(name))) { event.preventDefault(); setSelected(tabs[name === "9" ? tabs.length - 1 : Math.min(tabs.length - 1, Number(name) - 1)].key); }
      else if (active && (name === "tab" && modifier || name === "pageup" || name === "pagedown")) {
        event.preventDefault();
        const step = name === "pageup" || name === "tab" && event.shiftKey ? -1 : 1;
        if (name !== "tab" && event.shiftKey) reorder(active.key, Math.max(0, Math.min(tabs.length - 1, index + step)));
        else setSelected(tabs[(index + step + tabs.length) % tabs.length].key);
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  });
  const moveTab = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = tabs.findIndex(tab => tab.key === selected);
    const next = event.key === "ArrowRight" ? (index + 1) % tabs.length : event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length : event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : -1;
    if (next < 0) return;
    event.preventDefault(); setSelected(tabs[next].key);
    event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  };
  const toggleResources = () => { if (active) { setSelected(null); setMaximized(false); setRail("open"); } else setRail(rail ? "closed" : "open"); };
  return <div ref={layout} className={`session-workspace ${active ? "workspace-split" : ""} ${maximized ? "workspace-maximized" : ""} ${rail ? "workspace-rail-open" : ""}`} style={{ "--workspace-split": `${split}%` } as CSSProperties}>
    <section className="workspace-main" aria-label="Parent conversation" onFocusCapture={() => setFocus("main")} onPointerDownCapture={() => setFocus("main")}>
      <div className="workspace-conversation" data-session-pane={props.id}>
        <SessionView {...props} keyboardActive={focus === "main"} onResources={accept} reviewFiles={family.changes} onReviewChanges={run => open("changes", props.id, run ? familyRunId(props.id, run) : FAMILY_CHANGES_ID)} select={openAgent}
          headerActions={<button type="button" className="icon-button" aria-label="Session resources" aria-expanded={!active && rail} title="Session resources" onClick={toggleResources}><PanelRight className="size-4" /></button>} />
      </div>
      <aside className="workspace-resources" aria-label="Session resources">
        <ResourceCard resources={root} changes={family.changes} sources={family.sources} session={props.summary} open={kind => open(kind, props.id, kind === "changes" ? FAMILY_CHANGES_ID : undefined)} addAgent={props.launchChild} preview={openSource} />
      </aside>
    </section>
    {active && <>
      <div role="separator" tabIndex={0} aria-label="Conversation panel width" aria-orientation="vertical" aria-valuemin={30} aria-valuemax={70} aria-valuenow={split} className="workspace-divider"
        onPointerDown={event => { if (event.button !== 0) return; event.preventDefault(); event.currentTarget.setPointerCapture(event.pointerId); document.body.classList.add("resizing"); }}
        onPointerMove={event => {
          if (!event.currentTarget.hasPointerCapture(event.pointerId) || !layout.current) return;
          const rect = layout.current.getBoundingClientRect();
          if (!rect.width) return;
          dragWidth.current = Math.max(30, Math.min(70, (event.clientX - rect.left) / rect.width * 100));
          setDragSplit(dragWidth.current);
        }}
        onPointerUp={event => { finishResize(); event.currentTarget.releasePointerCapture(event.pointerId); }}
        onLostPointerCapture={finishResize} onDoubleClick={() => setSplit(50)}
        onKeyDown={event => { if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) { event.preventDefault(); setSplit(event.key === "Home" ? 30 : event.key === "End" ? 70 : Math.max(30, Math.min(70, split + (event.key === "ArrowLeft" ? -2 : 2)))); } }} />
      <aside className="workspace-dock" aria-label="Session tabs" onFocusCapture={() => setFocus("dock")} onPointerDownCapture={() => setFocus("dock")}>
        <div className="workspace-tabbar">
          <div role="tablist" aria-label="Session panels" className="workspace-tabs" onKeyDown={moveTab}>{tabs.map(tab => {
            const Icon = tabIcon(tab.kind), title = tabTitle(tab, sessions, resources, props.id);
            return <div key={tab.key} className={`workspace-tab ${selected === tab.key ? "is-selected" : ""} ${dragged === tab.key ? "is-dragging" : ""}`} draggable
              onMouseDown={event => { if (event.button === 1) event.preventDefault(); }}
              onAuxClick={event => { if (event.button === 1) { event.preventDefault(); event.stopPropagation(); closeTab(tab.key); } }}
              onContextMenu={event => { event.preventDefault(); contextTrigger.current = event.currentTarget; setMenu(false); setContextMenu(tab.key); }}
              onDragStart={event => { event.dataTransfer.setData("text/x-claudex-tab", tab.key); event.dataTransfer.effectAllowed = "move"; setDragged(tab.key); }} onDragEnd={() => setDragged(null)}
              onDragOver={event => { if (event.dataTransfer.types.includes("text/x-claudex-tab")) { event.preventDefault(); event.dataTransfer.dropEffect = "move"; } }}
              onDrop={event => { const key = event.dataTransfer.getData("text/x-claudex-tab"); if (tabs.some(value => value.key === key)) { event.preventDefault(); reorder(key, tabs.findIndex(value => value.key === tab.key)); setDragged(null); } }}>
              <button type="button" role="tab" id={`tab-${tab.key}`} aria-controls={`panel-${tab.key}`} aria-selected={selected === tab.key} tabIndex={selected === tab.key ? 0 : -1} title={title} onClick={() => { setSelected(tab.key); setMenu(false); }}><Icon className="size-3.5 shrink-0" /><span>{title}</span></button>
              <button type="button" aria-label={`Close ${title} tab`} className="workspace-tab-close" onClick={() => closeTab(tab.key)}><X className="size-3" /></button>
            </div>;
          })}</div>
          <div className="workspace-add-tab"><button ref={menuButton} type="button" className="icon-button" aria-label="Open a tab" aria-expanded={menu} title="Open a tab (Alt T)" onClick={() => { setContextMenu(null); setMenu(!menu); }}><Plus className="size-4" /></button>{menu && <div ref={menuElement} className="dropdown-menu workspace-tab-menu" role="menu" aria-label="Open panel"><div className="dropdown-content">{(["agents", "sources", "changes"] as const).map(kind => <button type="button" role="menuitem" key={kind} onClick={() => open(kind, active.sessionId)}>{kind === "agents" ? "Subagents" : kind === "sources" ? "Sources" : "Changes"}</button>)}<button type="button" role="menuitem" disabled={!closed.current.length} onClick={reopenTab}>Reopen closed tab</button></div></div>}</div>
          <button type="button" className="icon-button ml-auto" aria-label={maximized ? "Restore split view" : "Maximize panel"} onClick={() => setMaximized(!maximized)}>{maximized ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}</button>
          <button type="button" className="icon-button" aria-label="Close side panel" onClick={() => { setSelected(null); setMaximized(false); setFocus("main"); }}><PanelRight className="size-4" /></button>
        </div>
        {agentIds.map(id => <div key={id} id={`panel-agent:${id}`} role="tabpanel" aria-labelledby={tabs.some(tab => tab.key === `agent:${id}`) ? `tab-agent:${id}` : undefined} hidden={selected !== `agent:${id}`} className="workspace-tabpanel">
          <div className="workspace-agent" data-session-pane={id}><SessionView id={id} summary={sessions.find(session => session.id === id)} connected={props.connected} onChange={props.onChange} pinned={false} togglePin={() => {}} embedded active={active.sessionId === id} keyboardActive={focus === "dock" && selected === `agent:${id}`} onResources={accept} onReviewChanges={run => open("changes", id, run)} select={openAgent}
            headerActions={<button type="button" className="icon-button" aria-label="Agent resources" title="Agent resources" onClick={() => open("agents", id)}><PanelRight className="size-4" /></button>} /></div>
        </div>)}
        {tabs.filter(tab => tab.kind !== "agent").map(tab => <div key={tab.key} id={`panel-${tab.key}`} role="tabpanel" aria-labelledby={`tab-${tab.key}`} hidden={selected !== tab.key} className="workspace-tabpanel">
          {tab.kind === "agents" ? <AgentsPanel id={tab.sessionId} resources={resources[tab.sessionId]} sessions={sessions} select={openAgent} />
            : tab.kind === "sources" ? <SourcesPanel resources={resources[tab.sessionId]} family={family} inventory={inventory} agents={root?.children ?? []} sessionId={tab.sessionId} addSources={() => attachSources(tab.sessionId)} preview={openSource} />
              : <Suspense fallback={<div className="p-5"><Loading label="Opening changes" /></div>}><Changes key={tab.runId ?? "latest"} embedded runs={tab.sessionId === props.id ? family.runs : resources[tab.sessionId]?.runs ?? []} initialRun={tab.runId ?? (tab.sessionId === props.id ? FAMILY_CHANGES_ID : undefined)} close={() => closeTab(tab.key)} />{tab.sessionId === props.id && <div className="border-t border-line px-5 py-2 text-xs text-faint">{family.loading && <Loading label="Loading subagent changes" />}{family.error && <p role="status">Some subagent changes could not be loaded: {family.error}<button type="button" className="ml-2 underline" onClick={family.retry}>Retry</button></p>}{family.hasEarlier && <button type="button" disabled={family.loading} onClick={family.loadEarlier}>Load earlier subagent changes</button>}{root?.hasEarlier && <button type="button" className="ml-3" disabled={root.loadingEarlier} onClick={root.loadEarlier}>Load earlier managing agent changes</button>}</div>}</Suspense>}
        </div>)}
      </aside>
    </>}
    {contextMenu && <div ref={contextElement} role="menu" aria-label="Tab actions" className="dropdown-menu tab-context-menu"><div className="dropdown-content">
      <button type="button" role="menuitem" onClick={() => closeTab(contextMenu)}>Close tab<kbd>Alt W</kbd></button>
      <button type="button" role="menuitem" disabled={tabs.length < 2} onClick={() => closeGroup(contextMenu, false)}>Close other tabs</button>
      <button type="button" role="menuitem" disabled={tabs.at(-1)?.key === contextMenu} onClick={() => closeGroup(contextMenu, true)}>Close tabs to the right</button>
      <button type="button" role="menuitem" disabled={!closed.current.length} onClick={reopenTab}>Reopen closed tab<kbd>Alt Shift T</kbd></button>
    </div></div>}
    {preview && <Suspense fallback={<Loading label="Opening source" />}>
      {"images" in preview ? <SourceImagePreview images={preview.images} initialIndex={preview.index} close={() => setPreview(null)} />
        : preview.source.file && <FileReferenceScope sessionId={preview.source.sessionId} itemId={preview.source.itemId}>
          <FilePreview file={preview.source.file} close={() => setPreview(null)} />
        </FileReferenceScope>}
    </Suspense>}
  </div>;
}

function AgentAvatar({ id }: { id: string }) {
  const color = ["#ce77a0", "#d4bb51", "#cd8075", "#9c7dcc", "#68af99", "#7b9bcc"][[...id].reduce((sum, letter) => sum + letter.charCodeAt(0), 0) % 6];
  return <Flower2 aria-hidden className="agent-avatar size-5 shrink-0" style={{ color, fill: color }} />;
}

function ResourceCard({ resources, changes, sources, session, open, addAgent, preview }: { resources?: SessionResources; changes: ChangedFile[]; sources: FamilySource[]; session?: Session; open: (kind: "changes" | "agents" | "sources") => void; addAgent?: () => void; preview: OpenSource }) {
  const agents = resources?.children ?? [];
  const count = agents.filter(working).length;
  const entries = sources.map(sourceEntry);
  const images = entries.filter(isPreviewableImage).map(entry => entry.source);
  return <div className="resource-card">
    <div className="resource-project" title={resources?.session?.cwd || session?.cwd}>{project(resources?.session?.cwd || session?.cwd || "")}</div>
    <button type="button" className="resource-changes" onClick={() => open("changes")}><FileDiff className="size-3.5" /><span>Changes</span>{changes.length > 0 && <ChangeCounts files={changes} />}<ChevronRight className="ml-auto size-3.5 text-faint" /></button>
    <div className="resource-section"><div className="resource-heading"><button type="button" onClick={() => open("agents")}>Subagents</button>{addAgent && <button type="button" className="icon-button" aria-label="Launch subagent" title="Launch subagent" onClick={addAgent}><Plus className="size-3.5" /></button>}</div>
      <button type="button" className="resource-agent-summary" aria-label={`Open subagents (${agents.length})`} onClick={() => open("agents")}><span className="resource-avatars">{agents.slice(0, 4).map(agent => <AgentAvatar key={agent.thread_id} id={agent.thread_id} />)}</span><span>{count ? `${count} working` : agents.length ? `${agents.length} done` : "No subagents"}</span>{count > 0 && agents.length > count && <span className="text-faint">{agents.length - count} done</span>}</button>
    </div>
    <div className="resource-section"><div className="resource-heading"><button type="button" onClick={() => open("sources")}>Sources</button><button type="button" className="icon-button" aria-label="Add sources" title="Attach sources to your next message" disabled={!resources} onClick={resources?.addSources}><Plus className="size-3.5" /></button></div>
      {entries.slice(0, 3).map(entry => <SourceRow key={entry.source.id} entry={entry} preview={source => preview(source, images)} view="rail" />)}
      {!sources.length && <p className="resource-empty">Files, images, and links appear here</p>}
      <button type="button" className="resource-view-all" onClick={() => open("sources")}><Link2 className="size-3.5" />View all{sources.length > 0 && <span>{sources.length}</span>}</button>
    </div>
  </div>;
}

const sourceTypes = {
  image: { label: "Media", icon: Image },
  video: { label: "Media", icon: Video },
  document: { label: "Documents", icon: FileText },
  link: { label: "Links", icon: Link2 },
  other: { label: "Other", icon: File },
};
const sourceTypeOptions = ["All types", "Media", "Documents", "Links", "Other"].map(label => ({ label, value: label }));
const sourceGroupOptions = ["None", "Type", "Agent"].map(label => ({ label, value: label }));
const sourceOrigins = {
  attached: "Attached to the conversation",
  generated: "Generated by the agent",
  viewed: "Viewed by the agent",
  referenced: "Referenced in the conversation",
};

function sourceType(source: FamilySource, filename: string): keyof typeof sourceTypes {
  const { file } = source;
  const mime = file?.mime?.toLowerCase() || "";
  const extension = filename.split(".").slice(1).at(-1)?.toLowerCase() || "";
  if (file?.kind === "image" || mime.startsWith("image/") || /^(png|jpe?g|gif|webp|svg|avif|bmp|tiff?|heic|ico)$/.test(extension)) return "image";
  if (file?.kind === "video" || mime.startsWith("video/") || /^(mp4|webm|mov|m4v|avi|mkv|mpg|mpeg|ogv)$/.test(extension)) return "video";
  if (file?.kind === "document" || file?.kind === "transcript" || mime.startsWith("text/") || /^(pdf|docx?|pptx?|xlsx?|odt|ods|odp|md|markdown|txt|rtf|csv|tsv|log|jsonl?|ya?ml|toml|xml|ipynb)$/.test(extension)) return "document";
  if (source.href && /^https?:/i.test(source.href)) return "link";
  return "other";
}

function sourceEntry(source: FamilySource) {
  const filename = source.file?.name || (source.href ? fileLinkName(source.href) : source.name);
  const format = sourceType(source, filename);
  return { source, filename, format, typeLabel: sourceTypes[format].label };
}

function isPreviewableImage({ source, format }: ReturnType<typeof sourceEntry>): boolean {
  return format === "image" && (source.file ? source.file.kind === "image" : Boolean(source.href && isLocalFileLink(source.href)));
}

function SourceRow({ entry, preview, view }: { entry: ReturnType<typeof sourceEntry>; preview: (source: FamilySource) => void; view: "rail" | "list" | "hive" }) {
  const { source, filename, format } = entry;
  const { file, href, addedAt } = source;
  const time = addedAt === undefined ? null : <time className="source-time" dateTime={new Date(addedAt).toISOString()}
    title={`Recorded ${exactSourceTime(addedAt)}`}>{shortDateTime(addedAt)}</time>;
  const title = file?.source_path || href || source.name;
  const name = view === "hive" && format !== "link" ? filename : source.name;
  const Icon = sourceTypes[format].icon;
  const url = file?.content_url;
  const localContent = url && URL.canParse(url, window.location.origin) && new URL(url, window.location.origin).origin === window.location.origin;
  const visual = format === "image" && localContent ? <img src={url} alt="" loading="lazy" />
    : format === "video" && view === "hive" && localContent ? <><video src={url + "#t=0.001"} preload="metadata" muted playsInline /><CirclePlay className="source-play size-5" /></>
    : <Icon className={view === "hive" ? "size-6" : "size-4"} />;

  const body = <>
    <span className="source-visual" aria-hidden="true">{visual}</span>
    <span className="source-label">
      <span className="source-name">{name}</span>
      {view === "list" && <small className="source-meta"><span>{source.sessionName && <>{source.sessionName} · </>}<span>{sourceOrigins[source.origin]}</span></span>{time}</small>}
      {view === "hive" && time && <small>{time}</small>}
    </span>
  </>;
  return <div className={{ rail: "workspace-source is-compact", list: "workspace-source", hive: "workspace-source is-hive" }[view]} title={title}>
    {file || isPreviewableImage(entry) ? <button type="button" aria-label={"Preview " + name} aria-haspopup="dialog" onClick={() => preview(source)}>{body}</button>
      : <FileReferenceScope sessionId={source.sessionId} itemId={source.itemId}><FileLink href={href || ""} title={title}>{body}</FileLink></FileReferenceScope>}
  </div>;
}

function SourcesPanel({ resources, family, inventory, agents, sessionId, addSources, preview }: { resources?: SessionResources; family: ReturnType<typeof useFamilyResources>; inventory: ReturnType<typeof useSourceInventory>; agents: Child[]; sessionId: string; addSources: () => void; preview: OpenSource }) {
  const [view, setView] = usePreference("sources-view", "list", ["list", "hive"]);
  const [groupBy, setGroupBy] = usePreference("sources-group", "None", sourceGroupOptions.map(option => option.value));
  const [filter, setFilter] = usePreference("sources-type", "All types", sourceTypeOptions.map(option => option.value));
  const ids = new Set([sessionId]);
  for (const agent of agents) {
    let parent = agent.parent_id;
    const visited = new Set<string>();
    while (parent && !visited.has(parent)) {
      if (parent === sessionId) { ids.add(agent.thread_id); break; }
      visited.add(parent); parent = agents.find(value => value.thread_id === parent)?.parent_id || "";
    }
  }

  const merged = new Map(family.sources.filter(source => ids.has(source.sessionId)).map(source => [source.id, source]));
  for (const source of inventory.sources) {
    if (!ids.has(source.sessionId)) continue;
    const previous = merged.get(source.id);
    merged.set(source.id, previous ? withEarliestSourceTime(previous, source) : source);
  }
  const sources = [...merged.values()].map(sourceEntry);
  const filtered = sources.filter(entry => filter === "All types" || entry.typeLabel === filter);
  const groups = new Map<string, { label?: string; entries: typeof filtered }>();
  for (const entry of filtered) {
    const { source, typeLabel } = entry;
    const id = groupBy === "Agent" ? source.sessionId : groupBy === "Type" ? typeLabel : "";
    let group = groups.get(id);
    if (!group) {
      const label = groupBy === "Agent" ? source.sessionName || (source.sessionId === sessionId ? "This session" : source.sessionId)
        : groupBy === "Type" ? typeLabel : undefined;
      group = { label, entries: [] };
      groups.set(id, group);
    }
    group.entries.push(entry);
  }
  const images = [...groups.values()].flatMap(group => group.entries.filter(isPreviewableImage).map(entry => entry.source));

  return <div className="workspace-sources">
    <div className="workspace-panel-heading">
      <h2>Sources {sources.length > 0 && <span>{filter === "All types" ? sources.length : filtered.length + " of " + sources.length}</span>}</h2>
      <button type="button" className="icon-button" aria-label="Add sources" title="Attach sources to your next message" disabled={!resources} onClick={addSources}><Plus className="size-4" /></button>
    </div>
    {sources.length > 0 && <div className="source-toolbar">
      <Select value={filter} onChange={setFilter} label="Source type" options={sourceTypeOptions} />
      <Select value={groupBy} onChange={setGroupBy} label="Group by" options={sourceGroupOptions} className="source-group-select" />
      <div role="group" aria-label="Sources view" className="segmented source-view">
        <button type="button" className={view === "list" ? "selected" : ""} aria-pressed={view === "list"} onClick={() => setView("list")}><List className="size-3.5" aria-hidden="true" />List</button>
        <button type="button" className={view === "hive" ? "selected" : ""} aria-pressed={view === "hive"} onClick={() => setView("hive")}><Grid2X2 className="size-3.5" aria-hidden="true" />Hive</button>
      </div>
    </div>}
    {[...groups].map(([id, group]) => <section className="source-group" key={id}>
      {group.label && <h3>{group.label}</h3>}
      <div className={view === "hive" ? "source-hive" : undefined}>
        {group.entries.map(entry => <SourceRow key={entry.source.id} entry={entry} preview={source => preview(source, images)} view={view} />)}
      </div>
    </section>)}
    {!filtered.length && !inventory.loading && !inventory.error && <p className="workspace-empty">{sources.length ? "No sources match this type." : "Screenshots, files, and links from the conversation will appear here."}</p>}
    {inventory.loading && <div className="py-3"><Loading label="Finding earlier sources" /></div>}
    {inventory.error && <div role="status" className="py-3 text-xs text-removed-ink">Some earlier sources could not be loaded. {inventory.error}<button type="button" className="ml-2 underline" onClick={inventory.retry}>Retry</button></div>}
  </div>;
}

function AgentsPanel({ id, resources, sessions, select }: { id: string; resources?: SessionResources; sessions: Session[]; select: (id: string) => void }) {
  const [limit, setLimit] = useState(10);
  const agents = resources?.children ?? [], running = agents.filter(working), done = agents.filter(agent => !working(agent));
  const depth = resources?.session?.depth ?? 0;
  return <div className="workspace-agents">{[["Active", running], ["Done", done]] .map(([title, values]) => {
    const group = values as Child[], active = title === "Active";
    return <section key={String(title)} aria-label={`${title} subagents`}><h2>{String(title)} · {group.length}</h2>{!group.length && <p className="text-xs text-faint">No {active ? "active" : "completed"} subagents</p>}{group.slice(0, active ? group.length : limit).map(agent => {
      const session = sessions.find(value => value.id === agent.thread_id), parent = agents.find(value => value.thread_id === agent.parent_id);
      return <button key={agent.thread_id} type="button" className="workspace-agent-row" aria-label={`Open chat for ${agent.name}`} title={agent.agent_path || agent.cwd} style={{ paddingLeft: Math.max(0, Math.min(6, agent.depth - depth - 1)) * 16 }} onClick={() => select(agent.thread_id)}><AgentAvatar id={agent.thread_id} /><span className="min-w-0 flex-1"><span className="block truncate font-medium">{agent.name}</span>{agent.parent_id !== id && parent && <small className="mt-1 block truncate text-faint">{parent.name}<ChevronRight className="inline size-3" />{agent.agent_path?.split("/").pop() || "Subagent"}</small>}</span>{active ? <Status status={agent.status || "active"} /> : session?.updated_at ? <time title={exactTime(session.updated_at)}>{ago(session.updated_at)}</time> : <Status status={agent.status || "saved"} />}</button>;
    })}{!active && group.length > limit && <button type="button" className="workspace-load-more" onClick={() => setLimit(group.length)}>Show {group.length - limit} more</button>}</section>;
  })}</div>;
}
