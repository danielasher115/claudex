import { ChevronLeft, ChevronRight, Download, ExternalLink, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type MouseEvent, type PointerEvent } from "react";
import { api, type Artifact } from "../api";
import { CopyButton, Dialog, Loading } from "./shared";
import { Markdown, fenced } from "./Markdown";
import { fileLinkName, FileReferenceScope, mediaLinkKind, resolveFilePreview, useFileReference } from "./FileLinks";
import type { SessionSource } from "../sessionSources";
import "./FilePreview.css";

type PreviewProps = { file: Artifact; close: () => void };

const LANGUAGES: Record<string, string> = { py: "python", js: "javascript", jsx: "javascript", ts: "typescript", tsx: "typescript", json: "json", jsonl: "json", md: "markdown", sh: "bash", yml: "yaml", yaml: "yaml", toml: "ini", html: "xml", xml: "xml", css: "css", sql: "sql", rs: "rust", go: "go", cs: "csharp", diff: "diff", patch: "diff" };

function followSection(event: MouseEvent<HTMLDivElement>) {
  const anchor = event.target instanceof Element ? event.target.closest("a") : null;
  const href = anchor?.getAttribute("href");
  if (!href?.startsWith("#")) return;
  event.preventDefault();
  let target: string;
  try { target = decodeURIComponent(href.slice(1)); } catch { return; }
  const counts = new Map<string, number>();
  for (const heading of event.currentTarget.querySelectorAll<HTMLElement>("h1,h2,h3,h4,h5,h6")) {
    const base = (heading.textContent ?? "").toLowerCase().trim().replace(/[^\p{L}\p{N}\s_-]/gu, "").replace(/\s+/g, "-");
    const count = counts.get(base) ?? 0; counts.set(base, count + 1);
    if (target === (heading.id || (count ? `${base}-${count}` : base))) { heading.scrollIntoView({ block: "start" }); heading.tabIndex = -1; heading.focus({ preventScroll: true }); break; }
  }
}

export function FilePreview({ file, close }: PreviewProps) {
  return file.kind === "image" || file.kind === "video"
    ? <MediaDialog file={file} name={file.name} path={file.source_path} close={close} />
    : <DocumentPreview key={file.id} file={file} close={close} />;
}

interface GalleryNavigation {
  index: number; total: number; label: string; hasVideo: boolean; previous?: () => void; next?: () => void;
}
type GallerySource = SessionSource & { sessionId: string };

export function MediaGalleryPreview({ sources, initialIndex, label, close }: { sources: GallerySource[]; initialIndex: number; label: string; close: () => void }) {
  const [index, setIndex] = useState(initialIndex);
  const source = sources[index];
  const [loaded, setLoaded] = useState<{ source: GallerySource; file?: Artifact; error?: string }>();
  useEffect(() => {
    if (source.file || !source.href) return;
    const request = new AbortController();
    void resolveFilePreview(source, source.href, request.signal).then(file => {
      if (!request.signal.aborted) setLoaded(file.kind === "image" || file.kind === "video"
        ? { source, file } : { source, error: "This source could not be opened as media." });
    }).catch((failure: Error) => {
      if (!request.signal.aborted) setLoaded({ source, error: failure.message });
    });
    return () => request.abort();
  }, [source]);
  const resolved = loaded?.source === source ? loaded : undefined;
  const file = source.file ?? resolved?.file;
  const navigation = sources.length > 1 ? {
    index, total: sources.length, label,
    hasVideo: sources.some(entry => (entry.file?.kind ?? mediaLinkKind(entry.href ?? "")) === "video"),
    previous: index > 0 ? () => setIndex(current => Math.max(0, current - 1)) : undefined,
    next: index + 1 < sources.length ? () => setIndex(current => Math.min(sources.length - 1, current + 1)) : undefined,
  } : undefined;
  return <MediaDialog file={file} name={file?.name ?? fileLinkName(source.href ?? source.name)}
    path={file?.source_path ?? source.href} close={close} navigation={navigation} error={resolved?.error}
    linkedKind={source.href ? mediaLinkKind(source.href) : undefined} />;
}

function MediaDialog({ file, name, path, close, navigation, error, linkedKind }: {
  file?: Artifact; name: string; path?: string; close: () => void; navigation?: GalleryNavigation; error?: string; linkedKind?: "image" | "video";
}) {
  const contentUrl = file ? `/api/artifacts/${encodeURIComponent(file.id)}/content` : undefined;
  const kind = (file?.kind ?? linkedKind) === "video" ? "video" : "image";
  const openLabel = `Open ${kind} in new tab`;
  const itemLabel = navigation?.hasVideo ? "media" : "image";
  const galleryControls = useRef<HTMLDivElement>(null);
  const index = navigation?.index;
  useLayoutEffect(() => {
    const controls = galleryControls.current;
    const dialog = controls?.closest("dialog");
    if (!dialog?.open) return;
    const focused = dialog.ownerDocument.activeElement;
    if (dialog.contains(focused) && focused?.getAttribute("aria-disabled") !== "true") return;
    // Changing the file can remove the focused zoom control or file action.
    controls?.querySelector<HTMLButtonElement>('button[aria-disabled="false"]')?.focus({ preventScroll: true });
  }, [index, contentUrl]);

  const navigate = (event: KeyboardEvent<HTMLDialogElement>) => {
    if (!navigation || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
    const target = event.target as HTMLElement;
    if (target.matches("video") || target.matches(".file-preview-media-scroll") && target.scrollWidth > target.clientWidth) return;
    const go = event.key === "ArrowLeft" ? navigation.previous : event.key === "ArrowRight" ? navigation.next : undefined;
    if (go) { event.preventDefault(); go(); }
  };
  return <Dialog title={`Preview of ${name}`} subtitle={path} close={close} onKeyDown={navigation ? navigate : undefined} className="file-preview file-preview-media" actions={<>
    {navigation && <div ref={galleryControls} className="file-preview-navigation" role="group" aria-label={navigation.label}>
      <button type="button" className="icon-button" aria-label={`Previous ${itemLabel}`} title={`Previous ${itemLabel} (Left arrow)`} aria-disabled={!navigation.previous} tabIndex={navigation.previous ? 0 : -1} onClick={navigation.previous}><ChevronLeft className="size-4" /></button>
      <output aria-label={navigation.hasVideo ? "Media position" : "Image position"}>{navigation.index + 1} / {navigation.total}</output>
      <button type="button" className="icon-button" aria-label={`Next ${itemLabel}`} title={`Next ${itemLabel} (Right arrow)`} aria-disabled={!navigation.next} tabIndex={navigation.next ? 0 : -1} onClick={navigation.next}><ChevronRight className="size-4" /></button>
    </div>}
    {contentUrl && <>
      <a href={contentUrl} target="_blank" rel="noopener" className="icon-button" aria-label={openLabel} title={openLabel}><ExternalLink className="size-3.5" /></a>
      <a href={contentUrl} download={name} className="icon-button" aria-label="Download" title="Download"><Download className="size-3.5" /></a>
    </>}
  </>}>
    {file && contentUrl ? <MediaViewport key={file.id} file={file} contentUrl={contentUrl} />
      : <div className="p-5">{error ? <p role="alert" className="text-xs text-removed-ink">{error}</p> : <Loading label={`Opening ${kind}`} />}</div>}
  </Dialog>;
}

interface Dimensions { width: number; height: number }
interface MediaLimits extends Dimensions { clientWidth: number; clientHeight: number }

function MediaViewport({ file, contentUrl }: { file: Artifact; contentUrl: string }) {
  const image = file.kind === "image";
  const [size, setSize] = useState<Dimensions | null>(null);
  const [limits, setLimits] = useState<MediaLimits | null>(null);
  const [actualSize, setActualSize] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [failed, setFailed] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const measureLimits = useRef<HTMLDivElement>(null);
  const zoomCenter = useRef<{ x: number; y: number } | null>(null);
  const pan = useRef<{ pointerId: number; x: number; y: number; left: number; top: number } | null>(null);
  const dragged = useRef(false);
  const wider = Boolean(size && limits && size.width > limits.width);
  const taller = Boolean(size && limits && size.height > limits.height);
  const canZoom = wider || taller;
  const scale = size && limits ? Math.min(1,
    taller && !wider ? limits.clientWidth / size.width : 1,
    wider && !taller ? limits.clientHeight / size.height : 1) : 1;
  const zoomWidth = (size?.width ?? 288) * scale;
  const zoomHeight = (size?.height ?? 144) * scale;
  const scrollX = actualSize && Boolean(limits && zoomWidth > limits.width);
  const scrollY = actualSize && Boolean(limits && zoomHeight > limits.height);
  const mediaStyle = {
    "--media-width": `${size?.width ?? 288}px`,
    "--media-ratio": size ? size.width / size.height : 2,
    "--media-zoom-width": `${zoomWidth}px`,
    "--media-zoom-height": `${zoomHeight}px`,
    "--media-vertical-gutter": `${scrollY && limits ? limits.width - limits.clientWidth : 0}px`,
    "--media-horizontal-gutter": `${scrollX && limits ? limits.height - limits.clientHeight : 0}px`,
  } as CSSProperties;

  useLayoutEffect(() => {
    const element = measureLimits.current;
    if (!image || !size || !element) return;
    const measure = () => {
      const { offsetWidth: width, offsetHeight: height, clientWidth, clientHeight } = element;
      if (!width || !height) return;
      setLimits(previous => previous?.width === width && previous.height === height && previous.clientWidth === clientWidth &&
        previous.clientHeight === clientHeight ? previous : { width, height, clientWidth, clientHeight });
      if (size.width <= width && size.height <= height) setActualSize(false);
    };
    measure();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(element);
    return () => observer?.disconnect();
  }, [image, size]);

  useLayoutEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const center = actualSize ? zoomCenter.current : null;
    element.scrollLeft = center ? center.x * element.scrollWidth - element.clientWidth / 2 : 0;
    element.scrollTop = center ? center.y * element.scrollHeight - element.clientHeight / 2 : 0;
    zoomCenter.current = null;
  }, [actualSize]);

  function toggleZoom(event?: MouseEvent<HTMLButtonElement>) {
    if (event?.detail && dragged.current) return;
    if (!actualSize) {
      const bounds = event?.currentTarget.getBoundingClientRect();
      zoomCenter.current = event?.detail && bounds?.width && bounds.height
        ? { x: (event.clientX - bounds.left) / bounds.width, y: (event.clientY - bounds.top) / bounds.height }
        : { x: 0.5, y: 0.5 };
    }
    setActualSize(!actualSize);
  }

  function startPan(event: PointerEvent<HTMLButtonElement>) {
    if (pan.current || event.button !== 0) return;
    dragged.current = false;
    const element = viewport.current;
    if (!actualSize || !element || event.pointerType === "touch") return;
    pan.current = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, left: element.scrollLeft, top: element.scrollTop };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }

  function movePan(event: PointerEvent<HTMLButtonElement>) {
    const gesture = pan.current;
    const element = viewport.current;
    if (!gesture || !element || gesture.pointerId !== event.pointerId) return;
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    if (!dragged.current) {
      if (Math.hypot(dx, dy) < 4) return;
      dragged.current = true;
      setDragging(true);
    }
    element.scrollLeft = gesture.left - dx;
    element.scrollTop = gesture.top - dy;
  }

  function finishPan(event: PointerEvent<HTMLButtonElement>) {
    if (pan.current?.pointerId !== event.pointerId) return;
    pan.current = null;
    setDragging(false);
  }

  function updateSize(width: number, height: number) {
    if (width && height) setSize({ width, height });
  }
  const zoomLabel = actualSize ? "Fit image to window" : "View image at actual size";
  const surfaceLabel = actualSize ? `Fit ${file.name} to window` : `View ${file.name} at actual size`;
  return <div className="file-preview-media-viewport" style={mediaStyle} data-actual-size={actualSize || undefined}>
      {image && <div ref={measureLimits} className="file-preview-media-limits" aria-hidden="true" />}
      <div ref={viewport} className="file-preview-media-scroll" role="region" aria-label={image ? "Image preview" : "Video preview"}
        data-scroll-x={scrollX || undefined} data-scroll-y={scrollY || undefined} tabIndex={actualSize && !failed ? 0 : undefined}>
        <div className="file-preview-media-stage">
          {failed ? <p role="alert" className="m-auto p-4 text-sm text-removed-ink">Could not load this {image ? "image" : "video"}.</p>
            : image ? <button
                type="button"
                className="file-preview-image"
                aria-label={canZoom ? surfaceLabel : undefined}
                title={canZoom ? zoomLabel : undefined}
                disabled={!canZoom}
                tabIndex={-1}
                data-actual-size={actualSize || undefined}
                data-dragging={dragging || undefined}
                onClick={toggleZoom}
                onPointerDown={startPan}
                onPointerMove={movePan}
                onPointerUp={finishPan}
                onPointerCancel={finishPan}
                onLostPointerCapture={finishPan}
              >
                <img src={contentUrl} alt={file.name} draggable={false} onLoad={event => updateSize(event.currentTarget.naturalWidth, event.currentTarget.naturalHeight)} onError={() => setFailed(true)} />
              </button>
            : <video src={contentUrl} aria-label={file.name} controls preload="metadata" onLoadedMetadata={event => updateSize(event.currentTarget.videoWidth, event.currentTarget.videoHeight)} onError={() => setFailed(true)} />}
        </div>
      </div>
      {canZoom && !failed && <button type="button" className="file-preview-image-magnifier" aria-label={zoomLabel} title={zoomLabel} onClick={() => toggleZoom()}>
        {actualSize ? <ZoomOut className="size-4" /> : <ZoomIn className="size-4" />}
      </button>}
    </div>;
}

function DocumentPreview({ file, close }: PreviewProps) {
  const [preview, setPreview] = useState<{ text: string; summary: string; images: string[] } | null>(null);
  const [error, setError] = useState("");
  const [source, setSource] = useState(false);
  const reference = useFileReference();
  useEffect(() => {
    const controller = new AbortController();
    api<{ text: string; summary: string; images: string[] }>(`/api/artifacts/${file.id}/preview`, undefined, controller.signal)
      .then(data => { if (!controller.signal.aborted) setPreview(data); })
      .catch(failure => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, [file.id]);
  const text = preview ? (preview.summary ? `Transcript summary\n${preview.summary}\n\n` : "") + preview.text : "";
  const extension = file.name.toLowerCase().split(".").pop() ?? "";
  const markdown = ["md", "markdown", "mdown"].includes(extension) || file.mime === "text/markdown";
  return <Dialog title={`Preview of ${file.name}`} subtitle={file.source_path} close={close} className="file-preview" actions={<>
    {text && <><span className="hidden shrink-0 text-xs text-faint sm:inline">{text.replace(/\n$/, "").split("\n").length.toLocaleString()} lines</span><CopyButton text={text} label="Copy file content" /></>}
    <a href={file.content_url} download={file.name} className="secondary-button !px-2 !py-1"><Download className="size-3.5" />Download</a>
  </>}>{markdown && preview && <div className="shrink-0 border-b border-line px-4 py-2"><div role="group" aria-label="Markdown view" className="segmented !w-fit !p-0.5"><button type="button" className={source ? "" : "selected"} aria-pressed={!source} onClick={() => setSource(false)}>Preview</button><button type="button" className={source ? "selected" : ""} aria-pressed={source} onClick={() => setSource(true)}>Source</button></div></div>}<div className="min-h-0 overflow-auto">
    {!preview && !error && <div className="p-6"><Loading label="Loading preview" /></div>}
    {error && <p role="alert" className="p-6 text-sm text-removed-ink">Could not load this preview: {error}</p>}
    {text && (markdown && !source ? <div onClickCapture={followSection} className="file-preview-markdown px-6 py-4"><FileReferenceScope sessionId={reference?.sessionId} itemId={reference?.itemId ?? ""} documentId={file.id} documentPath={file.source_path}><Markdown text={text} /></FileReferenceScope></div> : <div className="px-4 py-1 [&_pre]:max-h-none"><Markdown text={fenced(text, LANGUAGES[extension])} /></div>)}
    {preview?.images.map((url, index) => <figure key={url} className="border-t border-line p-4"><figcaption className="mb-2 text-xs text-faint">{file.name} · {file.mime === "application/pdf" ? "Page" : "Figure"} {index + 1}</figcaption><img src={url} alt={`${file.name} ${file.mime === "application/pdf" ? "page" : "figure"} ${index + 1}`} className="mx-auto max-w-full object-contain" /></figure>)}
    {preview && !text && !preview.images.length && <p className="p-6 text-sm text-faint">No preview is available for this file. Download it to open the original.</p>}
  </div></Dialog>;
}
