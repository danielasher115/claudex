import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { FilePreview, MediaGalleryPreview } from "./FilePreview";
import { FileReferenceScope } from "./FileLinks";
import { useState } from "react";
import type { Artifact } from "../api";

const path = "/tmp/claude-1000/project/scratchpad/a-very-long-folder-name/reports/api-contract.md";
const source = "# API contract\n\nKeep **every field**.\n\n| Name | State |\n| --- | --- |\n| Queue | Ready |\n\n```python\nprint('ready')\n```\n";
const file: Artifact & { source_path: string } = { id: "contract", name: "api-contract.md", mime: "text/markdown", kind: "document", size: source.length, characters: source.length, pages: null, image_count: 0, status: "prepared", content_url: "/api/artifacts/contract/content", source_path: path };
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ text: source, summary: "", images: [] }), { headers: { "content-type": "application/json" } })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

test("Markdown opens rendered with headings and tables, while Source preserves the original document", async () => {
  render(<FilePreview file={file} close={vi.fn()} />);
  expect(await screen.findByRole("heading", { name: "API contract", level: 1 })).toBeTruthy();
  expect(screen.getByRole("table")).toBeTruthy();
  expect(screen.getByText("every field", { selector: "strong" })).toBeTruthy();
  expect(screen.getByText(path).getAttribute("title")).toBe(path);
  fireEvent.click(screen.getByRole("button", { name: "Source" }));
  expect(screen.queryByRole("table")).toBeNull();
  expect(document.querySelector("pre code.language-markdown")?.textContent).toBe(source);
  expect(screen.getByRole("button", { name: "Copy file content" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Download" }).getAttribute("download")).toBe("api-contract.md");
  fireEvent.click(screen.getByRole("button", { name: "Preview" }));
  expect(screen.getByRole("table")).toBeTruthy();
});

test("relative document links retain their document context and Escape closes only the nested preview", async () => {
  const closed = vi.fn();
  const fetch = vi.fn(async (url: string, init?: RequestInit) => new Response(JSON.stringify(init?.method === "POST" ? { ...file, id: "child", name: "child.txt", mime: "text/plain", source_path: "/tmp/child.txt" } : url.includes("/child/") ? { text: "Nested document contents", summary: "", images: [] } : { text: "# API contract\n\n[Related document](../child.txt)", summary: "", images: [] }), { headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetch);
  render(<FileReferenceScope sessionId="session" itemId="turn:message"><FilePreview file={file} close={closed} /></FileReferenceScope>);
  fireEvent.click(await screen.findByRole("button", { name: "Related document" }));
  await screen.findByText("Nested document contents");
  const posted = fetch.mock.calls.find(([, init]) => init?.method === "POST")!;
  expect(JSON.parse(posted[1]!.body as string)).toEqual({ item_id: "turn:message", href: "../child.txt", document_id: file.id, document_path: path });
  fireEvent(screen.getByRole("dialog", { name: "Preview of child.txt" }), new Event("cancel", { bubbles: true, cancelable: true }));
  expect(closed).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog", { name: "Preview of child.txt" })).toBeNull();
  expect(screen.getByRole("dialog", { name: "Preview of api-contract.md" })).toBeTruthy();
});

test("Markdown section links scroll within the preview instead of opening another page", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ text: "# API contract\n\n[Go to MCP](#mcp)\n\n## MCP\n\nEndpoint details", summary: "", images: [] }), { headers: { "content-type": "application/json" } })));
  const original = HTMLElement.prototype.scrollIntoView;
  const scroll = vi.fn(); HTMLElement.prototype.scrollIntoView = scroll;
  try {
    render(<FilePreview file={file} close={vi.fn()} />);
    const heading = await screen.findByRole("heading", { name: "MCP", level: 2 });
    fireEvent.click(screen.getByRole("link", { name: "Go to MCP" }));
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(scroll.mock.contexts[0]).toBe(heading);
  } finally { HTMLElement.prototype.scrollIntoView = original; }
});

const screenshot = { ...file, id: "screenshot", name: "screenshot.png", kind: "image", mime: "image/png", content_url: "/api/artifacts/screenshot/content" };

function mediaLimits(frame: HTMLElement, width: number, height: number, gutter = 0) {
  const bounds = { width, height };
  Object.defineProperties(frame.querySelector(".file-preview-media-limits")!, {
    offsetWidth: { get: () => bounds.width },
    offsetHeight: { get: () => bounds.height },
    clientWidth: { get: () => bounds.width - gutter },
    clientHeight: { get: () => bounds.height - gutter },
  });
  return bounds;
}

test("the viewport magnifier remains available while panning the full-size image", () => {
  render(<FilePreview file={screenshot} close={vi.fn()} />);
  const viewport = screen.getByRole("region", { name: "Image preview" });
  const element = screen.getByRole("img", { name: screenshot.name });
  Object.defineProperties(element, { naturalWidth: { value: 1800 }, naturalHeight: { value: 900 } });
  Object.defineProperties(viewport, {
    clientWidth: { value: 900 }, clientHeight: { value: 450 },
    scrollWidth: { value: 1800 }, scrollHeight: { value: 900 },
  });
  const frame = viewport.parentElement!;
  mediaLimits(frame, 900, 450);
  fireEvent.load(element);

  const magnifier = screen.getByRole("button", { name: "View image at actual size" });
  const surface = screen.getByRole("button", { name: "View screenshot.png at actual size" });
  expect(magnifier.parentElement).toBe(viewport.parentElement);
  vi.spyOn(surface, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 900, 450));
  expect(frame.style.getPropertyValue("--media-width")).toBe("1800px");
  expect(frame.style.getPropertyValue("--media-ratio")).toBe("2");
  fireEvent.click(surface, { detail: 1, clientX: 600, clientY: 150 });
  expect(screen.getByRole("button", { name: "Fit image to window" })).toBe(magnifier);
  expect(surface.hasAttribute("data-actual-size")).toBe(true);
  expect(viewport.scrollLeft).toBe(750);
  expect(viewport.scrollTop).toBe(75);

  fireEvent.pointerDown(surface, { pointerId: 1, pointerType: "mouse", button: 0, clientX: 300, clientY: 100 });
  fireEvent.pointerMove(surface, { pointerId: 1, pointerType: "mouse", clientX: 220, clientY: 70 });
  expect(surface.hasAttribute("data-dragging")).toBe(true);
  expect(viewport.scrollLeft).toBe(830);
  expect(viewport.scrollTop).toBe(105);
  fireEvent.pointerUp(surface, { pointerId: 1, pointerType: "mouse" });
  fireEvent.click(surface, { detail: 1 });
  expect(surface.hasAttribute("data-actual-size")).toBe(true);
  expect(surface.hasAttribute("data-dragging")).toBe(false);

  fireEvent.click(magnifier, { detail: 1 });
  expect(screen.getByRole("button", { name: "View image at actual size" })).toBe(magnifier);
  expect(viewport.scrollTop).toBe(0);
  expect(viewport.scrollLeft).toBe(0);
  fireEvent.click(magnifier);
  expect(surface.hasAttribute("data-actual-size")).toBe(true);
  expect(viewport.scrollTop).toBe(225);
  expect(viewport.scrollLeft).toBe(450);
});

test("gallery focus survives changing a zoomed image and returns to the opener on close", () => {
  const images = [screenshot, { ...screenshot, id: "middle", name: "middle.png" }, { ...screenshot, id: "last", name: "last.png" }];
  const sources = images.map(file => ({ id: file.id, name: file.name, origin: "attached" as const, sessionId: "session", itemId: file.id, file }));
  function Gallery() {
    const [open, setOpen] = useState(false);
    return <><button onClick={() => setOpen(true)}>Open gallery</button>{open && <MediaGalleryPreview sources={sources}
      initialIndex={0} label="Source images" close={() => setOpen(false)} />}</>;
  }

  render(<Gallery />);
  const opener = screen.getByRole("button", { name: "Open gallery" });
  opener.focus();
  fireEvent.click(opener);
  const dialog = screen.getByRole("dialog", { name: "Preview of screenshot.png" });
  expect(screen.getByRole("button", { name: "Previous image" }).tabIndex).toBe(-1);
  const image = screen.getByRole("img", { name: screenshot.name });
  Object.defineProperties(image, { naturalWidth: { value: 1800 }, naturalHeight: { value: 900 } });
  mediaLimits(screen.getByRole("region", { name: "Image preview" }).parentElement!, 900, 450);
  fireEvent.load(image);
  const zoom = screen.getByRole("button", { name: "View image at actual size" });
  fireEvent.click(zoom);
  zoom.focus();
  fireEvent.keyDown(zoom, { key: "ArrowRight" });
  expect(screen.getByRole("dialog", { name: "Preview of middle.png" })).toBe(dialog);
  const previous = screen.getByRole("button", { name: "Previous image" });
  expect(document.activeElement).toBe(previous);
  fireEvent.keyDown(previous, { key: "ArrowRight" });
  expect(screen.getByRole("dialog", { name: "Preview of last.png" })).toBe(dialog);
  expect(screen.getByRole("button", { name: "Next image" }).tabIndex).toBe(-1);
  fireEvent(dialog, new Event("cancel", { bubbles: true, cancelable: true }));
  expect(document.activeElement).toBe(opener);
});

test("actual size stays selected when a tall image fits the expanded width", () => {
  let resize: () => void = () => {};
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resize = callback; }
    observe() {}
    disconnect() {}
  });
  render(<FilePreview file={screenshot} close={vi.fn()} />);
  const viewport = screen.getByRole("region", { name: "Image preview" });
  const frame = viewport.parentElement!;
  const element = screen.getByRole("img", { name: screenshot.name });
  Object.defineProperties(element, { naturalWidth: { value: 1800 }, naturalHeight: { value: 2700 } });
  const bounds = mediaLimits(frame, 1802, 600, 20);
  fireEvent.load(element);
  fireEvent.click(screen.getByRole("button", { name: "View image at actual size" }));
  expect(frame.hasAttribute("data-actual-size")).toBe(true);
  expect(viewport.hasAttribute("data-scroll-x")).toBe(false);
  expect(viewport.hasAttribute("data-scroll-y")).toBe(true);
  expect(frame.style.getPropertyValue("--media-zoom-width")).toBe("1782px");
  expect(frame.style.getPropertyValue("--media-vertical-gutter")).toBe("20px");

  bounds.width = 1850;
  act(() => resize());
  expect(frame.style.getPropertyValue("--media-zoom-width")).toBe("1800px");
  expect(frame.hasAttribute("data-actual-size")).toBe(true);
  expect(screen.getByRole("button", { name: "Fit image to window" })).toBeTruthy();

  bounds.height = 2700;
  act(() => resize());
  expect(frame.hasAttribute("data-actual-size")).toBe(false);
  expect(screen.queryByRole("button", { name: "Fit image to window" })).toBeNull();
});

test("an image that already fits opens at its natural size and can open in a new tab", () => {
  render(<FilePreview file={screenshot} close={vi.fn()} />);
  const viewport = screen.getByRole("region", { name: "Image preview" });
  const element = screen.getByRole("img", { name: screenshot.name });
  Object.defineProperties(element, { naturalWidth: { value: 120 }, naturalHeight: { value: 70 } });
  mediaLimits(viewport.parentElement!, 700, 550, 20);
  fireEvent.load(element);

  expect(screen.queryByRole("button", { name: "View image at actual size" })).toBeNull();
  expect((element.parentElement as HTMLButtonElement).disabled).toBe(true);
  const open = screen.getByRole("link", { name: "Open image in new tab" });
  expect(open.getAttribute("href")).toBe(screenshot.content_url);
  expect(open.getAttribute("target")).toBe("_blank");
  expect(open.getAttribute("rel")).toBe("noopener");
  expect(screen.getByRole("link", { name: "Download" }).getAttribute("download")).toBe(screenshot.name);
  expect(fetch).not.toHaveBeenCalled();
});

test("linked videos use the native player without fetching a document preview", () => {
  const video = { ...file, id: "walkthrough", name: "walkthrough.mp4", kind: "video", mime: "video/mp4", content_url: "/api/artifacts/walkthrough/content" };
  render(<FilePreview file={video} close={vi.fn()} />);
  const player = screen.getByLabelText(video.name) as HTMLVideoElement;
  expect(player.getAttribute("src")).toBe(video.content_url);
  expect(player.controls).toBe(true);
  expect(player.preload).toBe("metadata");
  expect(screen.getByRole("link", { name: "Open video in new tab" }).getAttribute("href")).toBe(video.content_url);
  expect(screen.getByRole("link", { name: "Download" }).getAttribute("download")).toBe(video.name);
  expect(fetch).not.toHaveBeenCalled();
});
