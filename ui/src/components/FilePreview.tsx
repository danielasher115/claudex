import { Download, ExternalLink, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type MouseEvent, type PointerEvent } from "react";
import { api, type Artifact } from "../api";
import { CopyButton, Dialog, Loading } from "./shared";
import { Markdown, fenced } from "./Markdown";
import { FileReferenceScope, useFileReference } from "./FileLinks";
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
  const Preview = file.kind === "image" || file.kind === "video" ? MediaPreview : DocumentPreview;
  return <Preview key={file.id} file={file} close={close} />;
}

function MediaPreview({ file, close }: PreviewProps) {
  const image = file.kind === "image";
  const contentUrl = `/api/artifacts/${encodeURIComponent(file.id)}/content`;
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  const [canZoom, setCanZoom] = useState(false);
  const [actualSize, setActualSize] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [failed, setFailed] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const fitSize = useRef<HTMLDivElement>(null);
  const zoomCenter = useRef<{ x: number; y: number } | null>(null);
  const pan = useRef<{ pointerId: number; x: number; y: number; left: number; top: number } | null>(null);
  const dragged = useRef(false);
  const mediaStyle = {
    "--media-width": `${size?.width ?? 288}px`,
    "--media-height": `${size?.height ?? 144}px`,
    "--media-ratio": size ? size.width / size.height : 2,
  } as CSSProperties;

  useLayoutEffect(() => {
    const element = fitSize.current;
    if (!image || !size || !element) return;
    const measure = () => {
      const bounds = element.getBoundingClientRect();
      const scaled = size.width - bounds.width > 0.5 || size.height - bounds.height > 0.5;
      setCanZoom(scaled);
      if (!scaled) setActualSize(false);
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
  const openLabel = image ? "Open image in new tab" : "Open video in new tab";
  const zoomLabel = actualSize ? "Fit image to window" : "View image at actual size";
  const surfaceLabel = actualSize ? `Fit ${file.name} to window` : `View ${file.name} at actual size`;
  return <Dialog title={`Preview of ${file.name}`} subtitle={file.source_path} close={close} className="file-preview file-preview-media" actions={<>
    <a href={contentUrl} target="_blank" rel="noopener" className="icon-button" aria-label={openLabel} title={openLabel}><ExternalLink className="size-3.5" /></a>
    <a href={contentUrl} download={file.name} className="icon-button" aria-label="Download" title="Download"><Download className="size-3.5" /></a>
  </>}>
    <div className="file-preview-media-viewport" style={mediaStyle} data-actual-size={actualSize || undefined}>
      {image && <div ref={fitSize} className="file-preview-media-fit-size" aria-hidden="true" />}
      <div ref={viewport} className="file-preview-media-scroll" role="region" aria-label={image ? "Image preview" : "Video preview"} tabIndex={actualSize && !failed ? 0 : undefined}>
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
    </div>
  </Dialog>;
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
