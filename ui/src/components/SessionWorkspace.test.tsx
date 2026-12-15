import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Artifact, Child, Item, Session } from "../api";
import { SessionWorkspace } from "./SessionWorkspace";

vi.mock("./BackgroundShells", () => ({ BackgroundShells: () => null }));
const root: Session = { id: "root", title: "Build parser", preview: "", cwd: "/repo/parser", model: "codex", source: "agents", origin: "appServer", status: "idle", flags: [], created_at: 1, updated_at: 1, archived: false, can_send: true, reason: null, messages: [] };
const child: Session = { ...root, id: "child", title: "Review parser", parent_id: "root", root_id: "root", depth: 1 };
const children: Child[] = [{ thread_id: "child", parent_id: "root", name: child.title, cwd: "/repo/parser", depth: 1, status: "idle" }];
const screenshot: Artifact = { id: "screen", name: "parser.png", kind: "image", mime: "image/png", content_url: "/screen.png", size: 10, characters: 0, pages: null, image_count: 1, status: "ready" };
let items: Item[];
let childItems: Item[];
let fetcher: ReturnType<typeof vi.fn<(url: string, init?: RequestInit) => Promise<Response>>>;
const props = { id: "root", summary: root, sessions: [root, child], connected: true, onChange: vi.fn(), pinned: false, togglePin: vi.fn() };

beforeEach(() => {
  localStorage.clear();
  childItems = [{ id: "child-answer", type: "agentMessage", text: "Parser review complete" }];
  items = [{ id: "ask", type: "userMessage", content: [{ type: "text", text: "Fix parser edge cases" }], attachments: [screenshot] }];
  HTMLElement.prototype.showPopover = vi.fn(function (this: HTMLElement) { this.style.display = "block"; });
  HTMLElement.prototype.hidePopover = vi.fn(function (this: HTMLElement) { this.style.display = "none"; });
  HTMLElement.prototype.scrollIntoView = vi.fn();
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
  fetcher = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async url => new Response(JSON.stringify(url.endsWith("/view") ? {
    session: url.includes("/child/") ? child : root,
    children: url.includes("/child/") ? [] : children,
    history: { items: url.includes("/child/") ? childItems : items, source: "codex", next_cursor: null, warning: null },
  } : url.includes("/sources") ? { items: url.includes("/child/") ? childItems : items, next_cursor: null, source: "codex" } : { status: "available", processes: [] }), { status: 200 }));
  vi.stubGlobal("fetch", fetcher);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

async function open() {
  const view = render(<SessionWorkspace {...props} />);
  await screen.findByRole("button", { name: "Open subagents (1)" });
  return view;
}

test("agents open in deduplicated side tabs, preserving both chat drafts and the parent DOM", async () => {
  const navigate = vi.fn();
  render(<SessionWorkspace {...props} select={navigate} />);
  const parent = screen.getByRole("region", { name: "Parent conversation" });
  const parentDraft = within(parent).getByRole("textbox", { name: "Message Codex" });
  fireEvent.change(parentDraft, { target: { value: "Keep the parent task" } });
  fireEvent.click(await screen.findByRole("button", { name: "Open subagents (1)" }));
  fireEvent.click(screen.getByRole("button", { name: "Open chat for Review parser" }));
  const tab = await screen.findByRole("tab", { name: "Review parser" });
  const panel = screen.getByRole("tabpanel", { name: "Review parser" });
  await within(panel).findByText("Parser review complete");
  const childDraft = within(panel).getByRole("textbox", { name: "Message Codex" });
  fireEvent.change(childDraft, { target: { value: "Check another edge" } });
  expect((parentDraft as HTMLTextAreaElement).value).toBe("Keep the parent task");
  expect(navigate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("tab", { name: "Subagents" }));
  fireEvent.click(screen.getByRole("button", { name: "Open chat for Review parser" }));
  expect(screen.getAllByRole("tab", { name: "Review parser" })).toHaveLength(1);
  expect(screen.getByRole("tabpanel", { name: "Review parser" })).toBe(panel);
  expect((within(panel).getByRole("textbox", { name: "Message Codex" }) as HTMLTextAreaElement).value).toBe("Check another edge");
  expect(within(parent).getByRole("textbox", { name: "Message Codex" })).toBe(parentDraft);
  expect(tab.getAttribute("aria-selected")).toBe("true");
  fireEvent.click(within(panel).getByRole("button", { name: "Back to parent" }));
  expect(screen.queryByRole("complementary", { name: "Session tabs" })).toBeNull();
  expect((parentDraft as HTMLTextAreaElement).value).toBe("Keep the parent task");
});

test("sources show prepared screenshots, generated images, and real links with previews", async () => {
  items.push({ id: "created", type: "imageGeneration", images: [{ ...screenshot, id: "generated", name: "result.png" }] });
  items.push({ id: "answer", type: "agentMessage", text: "Read [guide](https://example.com/guide) and [report](/repo/report.md)." });
  await open();
  const rail = screen.getByRole("complementary", { name: "Session resources" });
  fireEvent.click(within(rail).getByRole("button", { name: "Sources" }));
  const panel = screen.getByRole("tabpanel", { name: "Sources" });
  expect(within(panel).getByText("Attached to the conversation")).toBeTruthy();
  expect(within(panel).getByText("Generated by the agent")).toBeTruthy();
  expect(within(panel).getByRole("link", { name: /^guide/ }).getAttribute("href")).toBe("https://example.com/guide");
  expect(within(panel).getByRole("button", { name: /^report/ }).getAttribute("aria-haspopup")).toBe("dialog");
  fireEvent.click(within(panel).getByRole("button", { name: "Preview result.png" }));
  const preview = await screen.findByRole("dialog", { name: "Preview of result.png" });
  expect(within(preview).getByRole("img", { name: "result.png" })).toBeTruthy();
  fireEvent.click(within(preview).getByRole("button", { name: "Close dialog" }));
  fireEvent.click(within(panel).getByRole("button", { name: "Add sources" }));
  expect(screen.getByRole("textbox", { name: "Message Codex" })).toBeTruthy();
  expect(screen.queryByRole("complementary", { name: "Session tabs" })).toBeNull();
});

test("Sources gallery follows the image order and opens linked images on demand", async () => {
  items[0].startedAtMs = Date.parse("2026-12-12T09:10:00Z");
  items.push(
    { id: "created", type: "imageGeneration", _completed_at: Date.parse("2026-12-12T09:11:00Z") / 1000,
      images: [{ ...screenshot, id: "generated", name: "result.png" }] },
    { id: "links", type: "agentMessage", text: "[Local image](/repo/photo.png) [Remote image](https://example.com/remote.png)" },
  );
  const normal = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((url: string, init?: RequestInit) => init?.method === "POST"
    ? Promise.resolve(new Response(JSON.stringify({ ...screenshot, id: "photo", name: "photo.png", source_path: "/repo/photo.png" }), { status: 200 }))
    : normal(url, init));
  await open();
  fireEvent.click(within(screen.getByRole("complementary", { name: "Session resources" })).getByRole("button", { name: "Sources" }));
  const panel = within(screen.getByRole("tabpanel", { name: "Sources" }));
  const recorded = panel.getByRole("button", { name: "Preview parser.png" }).querySelector("time");
  expect(recorded?.getAttribute("datetime")).toBe("2026-12-12T09:10:00.000Z");
  expect(panel.getByRole("button", { name: "Preview result.png" }).querySelector("time")?.getAttribute("datetime")).toBe("2026-12-12T09:11:00.000Z");
  expect(panel.getByRole("link", { name: /^Remote image/ }).querySelector("time")).toBeNull();

  fireEvent.click(panel.getByRole("button", { name: "Preview parser.png" }));
  const dialog = await screen.findByRole("dialog", { name: "Preview of parser.png" });
  expect(within(dialog).getByLabelText("Image position").textContent).toBe("1 / 3");
  expect(within(dialog).getByRole("button", { name: "Previous image" }).getAttribute("aria-disabled")).toBe("true");
  fireEvent.keyDown(dialog, { key: "ArrowRight" });
  expect(await screen.findByRole("dialog", { name: "Preview of result.png" })).toBe(dialog);
  expect(within(dialog).getByLabelText("Image position").textContent).toBe("2 / 3");
  expect(fetcher.mock.calls.some(([url]) => url.endsWith("/files/preview"))).toBe(false);

  fireEvent.click(within(dialog).getByRole("button", { name: "Next image" }));
  expect(await within(dialog).findByRole("img", { name: "photo.png" })).toBeTruthy();
  const request = fetcher.mock.calls.find(([url]) => url.endsWith("/files/preview"))!;
  expect(request[0]).toBe("/api/sessions/root/files/preview");
  expect(JSON.parse(String(request[1]?.body))).toEqual({ item_id: "links", href: "/repo/photo.png" });
  expect(within(dialog).getByRole("button", { name: "Next image" }).getAttribute("aria-disabled")).toBe("true");
  fireEvent.keyDown(dialog, { key: "ArrowLeft" });
  expect(within(dialog).getByRole("img", { name: "result.png" })).toBeTruthy();
  fireEvent.click(within(dialog).getByRole("button", { name: "Close dialog" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("Sources filters and groups files in Hive while preserving scoped previews and external links", async () => {
  items.push({ id: "answer", type: "agentMessage", text: "[Guide](https://example.com/guide) and [Spec](/repo/spec.pdf#p=1)." });
  childItems = [{
    id: "child-recording",
    type: "agentMessage",
    text: "[Recording](/repo/demo.MP4#t=2) and [Remote image](https://example.com/image.png?size=large).",
  }];
  await open();
  fireEvent.click(within(screen.getByRole("complementary", { name: "Session resources" })).getByRole("button", { name: "Sources" }));
  const panel = within(screen.getByRole("tabpanel", { name: "Sources" }));
  expect(panel.getByRole("button", { name: "List" }).getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(panel.getByRole("button", { name: "Hive" }));
  expect(panel.getByRole("button", { name: "Preview parser.png" }).querySelector("img")?.getAttribute("src")).toBe("/screen.png");
  expect((await panel.findByRole("button", { name: "demo.MP4" })).getAttribute("aria-haspopup")).toBe("dialog");
  const remote = panel.getByRole("link", { name: "image.png" });
  expect(remote.getAttribute("href")).toBe("https://example.com/image.png?size=large");
  expect(remote.querySelector("img,video")).toBeNull();
  expect(panel.queryByText("Attached to the conversation")).toBeNull();

  fireEvent.click(panel.getByRole("combobox", { name: "Group by" }));
  fireEvent.click(within(panel.getByRole("listbox", { name: "Group by" })).getByRole("option", { name: "Type" }));
  expect(panel.getByRole("heading", { name: "Media" })).toBeTruthy();
  expect(panel.getByRole("heading", { name: "Documents" })).toBeTruthy();
  expect(panel.getByRole("heading", { name: "Links" })).toBeTruthy();

  fireEvent.click(panel.getByRole("combobox", { name: "Source type" }));
  fireEvent.click(within(panel.getByRole("listbox", { name: "Source type" })).getByRole("option", { name: "Media" }));
  expect(panel.queryByRole("button", { name: "spec.pdf" })).toBeNull();
  expect(panel.queryByRole("link", { name: "Guide" })).toBeNull();
  expect(panel.getByRole("button", { name: "demo.MP4" })).toBeTruthy();

  fireEvent.click(panel.getByRole("combobox", { name: "Group by" }));
  fireEvent.click(within(panel.getByRole("listbox", { name: "Group by" })).getByRole("option", { name: "Agent" }));
  expect(panel.getByRole("heading", { name: root.title })).toBeTruthy();
  const childGroup = panel.getByRole("heading", { name: child.title }).closest("section")!;
  expect(within(childGroup).getByRole("button", { name: "demo.MP4" })).toBeTruthy();
});

test("changes open in a tab without covering the parent and tabs support keyboard navigation", async () => {
  items.push({ id: "run", type: "turn", turn_id: "t", diff: "--- a/parser.ts\n+++ b/parser.ts\n@@ -1 +1 @@\n-old\n+fixed\n" });
  await open();
  const rail = screen.getByRole("complementary", { name: "Session resources" });
  fireEvent.click(within(rail).getByRole("button", { name: /^Changes/ }));
  await screen.findByRole("table", { name: "Diff for parser.ts" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("region", { name: "Parent conversation" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Open a tab" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Sources" }));
  const tabs = screen.getByRole("tablist", { name: "Session panels" });
  fireEvent.keyDown(tabs, { key: "ArrowLeft" });
  expect(screen.getByRole("tab", { name: "Changes" }).getAttribute("aria-selected")).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "Maximize panel" }));
  expect(screen.getByRole("button", { name: "Restore split view" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Close Changes tab" }));
  expect(screen.getByRole("tab", { name: "Sources" }).getAttribute("aria-selected")).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "Close Sources tab" }));
  expect(screen.queryByRole("complementary", { name: "Session tabs" })).toBeNull();
  await waitFor(() => expect(fetcher).toHaveBeenCalled());
});


test("child resource tabs keep their own diff live after closing the chat tab", async () => {
  const patch = (text: string) => [{ id: "child-run", type: "turn", turn_id: "child-turn", diff: `--- a/child.ts\n+++ b/child.ts\n@@ -1 +1 @@\n-old\n+${text}\n` }];
  childItems = patch("first change");
  const view = await open();
  fireEvent.click(screen.getByRole("button", { name: "Open subagents (1)" }));
  fireEvent.click(screen.getByRole("button", { name: "Open chat for Review parser" }));
  const chat = await screen.findByRole("tabpanel", { name: "Review parser" });
  await within(chat).findByText("1 file changed");
  fireEvent.click(within(chat).getByRole("button", { name: "Review latest file changes" }));
  const changes = await screen.findByRole("tabpanel", { name: "Changes · Review parser" });
  await within(changes).findByRole("table", { name: "Diff for child.ts" });
  fireEvent.click(screen.getByRole("button", { name: "Close Review parser tab" }));
  childItems = patch("changed again");
  view.rerender(<SessionWorkspace {...props} sessions={[root, { ...child, revision: "new" }]} />);
  await waitFor(() => expect(within(changes).getByRole("table", { name: "Diff for child.ts" }).textContent).toContain("changed again"));
  expect(screen.queryByRole("tab", { name: "Review parser" })).toBeNull();
  expect(screen.getByRole("tab", { name: "Changes · Review parser" }).getAttribute("aria-selected")).toBe("true");
});

test("Sources finds earlier parent and child files without opening their transcript pages", async () => {
  const priorReply = fetcher.getMockImplementation() as (url: string) => Promise<Response>;
  fetcher.mockImplementation(async (url: string) => {
    if (!url.includes("view=inventory")) return priorReply(url);
    const childPage = url.includes("/child/");
    const page = url.includes("cursor=");
    const file = { ...screenshot, id: childPage ? "child-early" : "parent-early", name: childPage ? "child-early.png" : "parent-early.png" };
    return new Response(JSON.stringify({
      items: page ? [{ id: file.id, type: "userMessage", attachments: [file] }] : [],
      next_cursor: page ? null : "older", source: "codex",
    }), { status: 200 });
  });
  await open();
  const rail = screen.getByRole("complementary", { name: "Session resources" });
  fireEvent.click(within(rail).getByRole("button", { name: "Sources" }));
  const panel = within(screen.getByRole("tabpanel", { name: "Sources" }));
  expect(await panel.findByRole("button", { name: "Preview parent-early.png" })).toBeTruthy();
  expect(await panel.findByRole("button", { name: "Preview child-early.png" })).toBeTruthy();
  expect(fetcher.mock.calls.some(([url]) => String(url).includes("/history?") || url === "/api/sessions/child/view")).toBe(false);
  expect(fetcher.mock.calls.filter(([url]) => String(url).includes("view=inventory"))).toHaveLength(4);
});


test("browser-style tab gestures support middle close, reopen, cycling, numbering and reordering", async () => {
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Open subagents (1)" }));
  fireEvent.click(screen.getByRole("button", { name: "Open a tab" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Sources" }));
  fireEvent.keyDown(window, { altKey: true, key: "PageUp" });
  expect(screen.getByRole("tab", { name: "Subagents" }).getAttribute("aria-selected")).toBe("true");
  fireEvent.keyDown(window, { altKey: true, key: "9" });
  expect(screen.getByRole("tab", { name: "Sources" }).getAttribute("aria-selected")).toBe("true");
  fireEvent(screen.getByRole("tab", { name: "Sources" }), new MouseEvent("auxclick", { bubbles: true, button: 1 }));
  expect(screen.queryByRole("tab", { name: "Sources" })).toBeNull();
  fireEvent.keyDown(window, { altKey: true, shiftKey: true, key: "T" });
  expect(screen.getByRole("tab", { name: "Sources" }).getAttribute("aria-selected")).toBe("true");
  fireEvent.keyDown(window, { ctrlKey: true, shiftKey: true, key: "PageUp" });
  expect(screen.getAllByRole("tab").map(tab => tab.textContent)).toEqual(["Sources", "Subagents"]);
  fireEvent.keyDown(window, { ctrlKey: true, key: "w" });
  expect(screen.queryByRole("tab", { name: "Sources" })).toBeNull();
  fireEvent.keyDown(window, { ctrlKey: true, shiftKey: true, key: "T" });
  expect(screen.getAllByRole("tab").map(tab => tab.textContent)).toEqual(["Sources", "Subagents"]);
  const dragged = new Map<string, string>();
  const dataTransfer = { types: ["text/x-claudex-tab"], setData: (type: string, value: string) => dragged.set(type, value), getData: (type: string) => dragged.get(type), effectAllowed: "", dropEffect: "" };
  fireEvent.dragStart(screen.getByRole("tab", { name: "Sources" }).parentElement!, { dataTransfer });
  fireEvent.drop(screen.getByRole("tab", { name: "Subagents" }).parentElement!, { dataTransfer });
  expect(screen.getAllByRole("tab").map(tab => tab.textContent)).toEqual(["Subagents", "Sources"]);
  fireEvent.contextMenu(screen.getByRole("tab", { name: "Subagents" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Close tabs to the right" }));
  expect(screen.getAllByRole("tab").map(tab => tab.textContent)).toEqual(["Subagents"]);
});

test("Sources include files from unopened subagents and retain child preview scope", async () => {
  childItems = [{ id: "child-image", type: "imageView", images: [{ ...screenshot, id: "from-child", name: "child.png" }] }];
  await open();
  const parent = screen.getByRole("region", { name: "Parent conversation" });
  expect(within(parent).queryByRole("button", { name: "Review changes" })).toBeNull();
  fireEvent.click(within(screen.getByRole("complementary", { name: "Session resources" })).getByRole("button", { name: "Sources" }));
  const panel = screen.getByRole("tabpanel", { name: "Sources" });
  fireEvent.click(await within(panel).findByRole("button", { name: "Preview child.png" }));
  expect(await screen.findByRole("dialog", { name: "Preview of child.png" })).toBeTruthy();
  await waitFor(() => expect(fetcher.mock.calls.some(([url]) => url === "/api/sessions/child/sources?view=inventory")).toBe(true));
  expect(fetcher.mock.calls.some(([url]) => String(url) === "/api/sessions/child/view")).toBe(false);
});

test("a running subagent's generated media appears in the parent's already-open Sources", async () => {
  const view = render(<SessionWorkspace {...props} sessions={[{ ...root, revision: "root:family:aaaaaaaaaaaaaaaa" }, { ...child, status: "active", revision: "child-before" }]} />);
  const resources = screen.getByRole("complementary", { name: "Session resources" });
  await within(resources).findByRole("button", { name: "Open subagents (1)" });
  fireEvent.click(within(resources).getByRole("button", { name: "Sources" }));
  const panel = within(screen.getByRole("tabpanel", { name: "Sources" }));
  await waitFor(() => {
    expect(fetcher.mock.calls.some(([url]) => url === "/api/sessions/child/sources?view=inventory")).toBe(true);
    expect(panel.queryByText("Finding earlier sources")).toBeNull();
  });

  childItems = [{ id: "new-child-image", type: "imageGeneration",
    images: [{ ...screenshot, id: "fresh-child", name: "fresh-child.png" }] }];
  view.rerender(<SessionWorkspace {...props} sessions={[{ ...root, revision: "root:family:bbbbbbbbbbbbbbbb" }, { ...child, status: "active", revision: "child-after" }]} />);
  fireEvent.click(await panel.findByRole("button", { name: "Preview fresh-child.png" }, { timeout: 3000 }));
  expect(await screen.findByRole("dialog", { name: "Preview of fresh-child.png" })).toBeTruthy();
  expect(fetcher.mock.calls.filter(([url]) => url === "/api/sessions/root/sources?view=inventory")).toHaveLength(1);
  expect(fetcher.mock.calls.some(([url]) => url === "/api/sessions/child/view")).toBe(false);
});

test("parent Changes includes unopened child patches while Sources keeps the same child scope", async () => {
  childItems = [
    { id: "child-run", type: "turn", turn_id: "child-turn", diff: "--- a/parser.ts\n+++ b/parser.ts\n@@ -1 +1 @@\n-old\n+child fix\n" },
    { id: "child-report", type: "agentMessage", text: "[Child report](/repo/child-report.md)" },
  ];
  await open();
  const rail = screen.getByRole("complementary", { name: "Session resources" });
  fireEvent.click(within(rail).getByRole("button", { name: /^Changes/ }));
  const panel = screen.getByRole("tabpanel", { name: "Changes" });
  await within(panel).findByRole("table", { name: "Diff for parser.ts" });
  expect(within(panel).getByRole("combobox", { name: "Run" }).textContent).toContain("All agents");
  expect(within(panel).getByText("1 file change")).toBeTruthy();
  expect(within(panel).getByRole("table").textContent).toContain("child fix");
  expect(within(rail).getByLabelText("1 lines added")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Open a tab" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Sources" }));
  expect(within(screen.getByRole("tabpanel", { name: "Sources" })).getByRole("button", { name: /^Child report/ })).toBeTruthy();
  expect(fetcher.mock.calls.filter(([url]) => url === "/api/sessions/child/sources")).toHaveLength(1);
  expect(fetcher.mock.calls.some(([url]) => url === "/api/sessions/child/view")).toBe(false);
});

test("parent Changes distinguishes managing and child agent runs for the same file path", async () => {
  const patch = (value: string) => `--- a/parser.ts\n+++ b/parser.ts\n@@ -1 +1 @@\n-old\n+${value}\n`;
  items.push({ id: "root-run", type: "turn", turn_id: "root-turn", diff: patch("manager fix") });
  childItems = [{ id: "child-run", type: "turn", turn_id: "child-turn", diff: patch("worker fix") }];
  await open();
  const rail = screen.getByRole("complementary", { name: "Session resources" });
  fireEvent.click(within(rail).getByRole("button", { name: /^Changes/ }));
  const panel = screen.getByRole("tabpanel", { name: "Changes" });
  await within(panel).findByText("2 file changes");
  fireEvent.click(within(panel).getByRole("button", { name: "Review parser: parser.ts" }));
  expect(within(panel).getByRole("table").textContent).toContain("worker fix");
  fireEvent.click(within(panel).getByRole("combobox", { name: "Run" }));
  fireEvent.click(screen.getByRole("option", { name: /Build parser · Run .*root-turn/ }));
  expect(within(panel).getByRole("table").textContent).toContain("manager fix");
  fireEvent.click(within(panel).getByRole("combobox", { name: "Run" }));
  fireEvent.click(screen.getByRole("option", { name: /Review parser · Run .*child-turn/ }));
  expect(within(panel).getByRole("table").textContent).toContain("worker fix");
});

test("Sources remembers layout, grouping and filters when the workspace is reopened", async () => {
  const selectSources = () => fireEvent.click(within(screen.getByRole("complementary", { name: "Session resources" })).getByRole("button", { name: "Sources" }));
  const first = await open();
  selectSources();
  let panel = within(screen.getByRole("tabpanel", { name: "Sources" }));
  fireEvent.click(panel.getByRole("button", { name: "Hive" }));
  fireEvent.click(panel.getByRole("combobox", { name: "Group by" }));
  fireEvent.click(screen.getByRole("option", { name: "Agent" }));
  fireEvent.click(panel.getByRole("combobox", { name: "Source type" }));
  fireEvent.click(screen.getByRole("option", { name: "Media" }));
  first.unmount();

  await open();
  selectSources();
  panel = within(screen.getByRole("tabpanel", { name: "Sources" }));
  expect(panel.getByRole("button", { name: "Hive", pressed: true })).toBeTruthy();
  expect(panel.getByRole("combobox", { name: "Group by" }).textContent).toContain("Agent");
  expect(panel.getByRole("combobox", { name: "Source type" }).textContent).toContain("Media");
});

test("delivery mode stays in sync between the parent and open child chat", async () => {
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Open subagents (1)" }));
  fireEvent.click(screen.getByRole("button", { name: "Open chat for Review parser" }));
  const main = within(screen.getByRole("region", { name: "Parent conversation" }));
  const childChat = within(screen.getByRole("tabpanel", { name: "Review parser" }));
  const delivery = { name: "Delivery mode" };
  fireEvent.click(childChat.getByRole("combobox", delivery));
  fireEvent.click(screen.getByRole("option", { name: "After current work" }));
  expect(main.getByRole("combobox", delivery).textContent).toContain("After current work");
  expect(childChat.getByRole("combobox", delivery).textContent).toContain("After current work");
  expect(localStorage.getItem("delivery-mode")).toBe("queue");
});

test("the workspace restores the open tabs, their order and selection for that session", async () => {
  const view = await open();
  fireEvent.click(screen.getByRole("button", { name: "Open subagents (1)" }));
  fireEvent.click(screen.getByRole("button", { name: "Open chat for Review parser" }));
  fireEvent.click(screen.getByRole("button", { name: "Agent resources" }));
  const tabList = within(screen.getByRole("tablist", { name: "Session panels" }));
  fireEvent.keyDown(window, { altKey: true, shiftKey: true, key: "PageUp" });
  const order = tabList.getAllByRole("tab").map(tab => tab.textContent);
  expect(order).toEqual(["Subagents", "Subagents · Review parser", "Review parser"]);
  fireEvent.click(within(screen.getByRole("complementary", { name: "Session tabs" })).getByRole("button", { name: "Maximize panel" }));
  view.unmount();

  const alternate = render(<SessionWorkspace {...props} id="another-session" />);
  expect(screen.queryByRole("tablist", { name: "Session panels" })).toBeNull();
  alternate.unmount();

  render(<SessionWorkspace {...props} />);
  expect(within(screen.getByRole("tablist", { name: "Session panels" })).getAllByRole("tab").map(tab => tab.textContent)).toEqual(order);
  expect(screen.getByRole("tab", { name: "Subagents · Review parser", selected: true })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Restore split view" })).toBeTruthy();
});

test("an invalid stored tab cannot become the active panel", () => {
  localStorage.setItem("workspace-tabs:root", JSON.stringify({
    tabs: [{ kind: "obsolete", sessionId: "root" }, { kind: "agent", sessionId: "../bad" }],
    selected: "obsolete:root",
    maximized: true,
  }));
  render(<SessionWorkspace {...props} />);
  expect(screen.queryByRole("tablist", { name: "Session panels" })).toBeNull();
});
